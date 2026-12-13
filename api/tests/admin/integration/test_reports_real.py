"""Request log, overview, bans and cost analysis on real data."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from ipaddress import ip_address, ip_network
from typing import Any
from uuid import UUID, uuid4

import pytest
from scb_core.bots import BotView
from scb_core.db.enums import (
    BanKind,
    BanScope,
    ItemState,
    PriceSource,
    ProviderKind,
    RequestKind,
    SourceKind,
    UsageStage,
)
from scb_core.db.models import (
    Ban,
    KnowledgeChunk,
    KnowledgeSource,
    ModelPrice,
    RequestRecord,
    StageUsage,
)

from .conftest import RealHarness


async def add_request(h: RealHarness, bot: BotView | None, **kw: Any) -> int:
    defaults = dict(
        kind=RequestKind.CHAT,
        ip_hash="h1",
        outcome="answered",
        label="answered",
        message="hello there",
        reply="hi",
        session_id="s1",
        ip=ip_address("203.0.113.9"),
        bot_id=bot.id if bot else None,
        country="DE",
    )
    row = RequestRecord(**{**defaults, **kw})
    async with h.database.session() as s:
        s.add(row)
        await s.commit()
        return row.id


async def add_usage(h: RealHarness, bot: BotView, request_id: int | None, **kw: Any) -> None:
    defaults = dict(
        bot_id=bot.id,
        request_id=request_id,
        stage=UsageStage.ANSWER,
        provider_kind="openai",
        model_name="gpt-x",
        input_tokens=1000,
        output_tokens=100,
        cost_usd=Decimal("0.01"),
        latency_ms=250,
        model_requests=1,
    )
    async with h.database.session() as s:
        s.add(StageUsage(**{**defaults, **kw}))
        await s.commit()


class TestRequestLog:
    async def test_filters_and_paging(self, admin: RealHarness, bot: BotView) -> None:
        ids = [await add_request(admin, bot, message=f"message {i}") for i in range(5)]
        await add_request(
            admin, bot, label="off_topic", outcome="deflected", ip_hash="h2", country="FR"
        )
        page = (await admin.get("/requests?limit=4")).json()
        assert len(page["items"]) == 4 and page["next_cursor"]
        assert page["items"][0]["label"] == "off_topic"  # newest first
        rest = (await admin.get(f"/requests?limit=4&cursor={page['next_cursor']}")).json()
        assert len(rest["items"]) >= 2 and rest["next_cursor"] is None
        seen = [r["id"] for r in page["items"] + rest["items"]]
        assert len(seen) == len(set(seen))
        assert ids[0] in seen
        assert len((await admin.get("/requests?label=off_topic")).json()["items"]) == 1
        assert len((await admin.get("/requests?country=fr")).json()["items"]) == 1
        assert len((await admin.get("/requests?ip_hash=h2")).json()["items"]) == 1
        assert (
            len(
                (await admin.get("/requests?ip=203.0.113.9&kind=chat&label=answered")).json()[
                    "items"
                ]
            )
            == 5
        )
        assert (await admin.get("/requests?q=message 3")).json()["items"][0][
            "message"
        ] == "message 3"
        assert (await admin.get(f"/requests?bot_id={uuid4()}")).json()["items"] == []
        assert (await admin.get("/requests?cursor=abc")).status_code == 400

    async def test_search_text_is_literal(self, admin: RealHarness, bot: BotView) -> None:
        await add_request(admin, bot, message="100% sure")
        await add_request(admin, bot, message="nothing special")
        hits = (await admin.get("/requests?q=%25")).json()["items"]
        assert [h["message"] for h in hits] == ["100% sure"]

    async def test_detail_has_usage_and_totals(self, admin: RealHarness, bot: BotView) -> None:
        rid = await add_request(admin, bot)
        await add_usage(admin, bot, rid)
        await add_usage(
            admin, bot, rid, stage=UsageStage.JUDGE, cost_usd=Decimal("0.002"), latency_ms=100
        )
        detail = (await admin.get(f"/requests/{rid}")).json()
        assert [u["stage"] for u in detail["usage"]] == ["answer", "judge"]
        assert detail["totals"] == {
            "input_tokens": 2000,
            "output_tokens": 200,
            "cost_usd": "0.012000",
            "latency_ms": 350,
        }
        listed = (await admin.get("/requests?limit=1")).json()["items"][0]
        assert listed["usage"] == [] and listed["totals"]["cost_usd"] == "0.012000"
        assert listed["bot_name"] == bot.name and listed["ip"] == "203.0.113.9"
        assert (await admin.get("/requests/999999")).status_code == 404

    async def test_audit_rows_are_searchable_by_prefix(self, admin: RealHarness) -> None:
        await admin.post("/bots", json={"name": "x"})
        rows = (await admin.get("/requests?kind=security&event_prefix=admin.")).json()["items"]
        assert {r["event"] for r in rows} >= {"admin.bot.create", "admin.auth.login"}
        assert (await admin.get("/requests?event_prefix=admin_")).json()["items"] == []

    async def test_score_history_lists_scored_events(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        await add_request(
            admin,
            bot,
            kind=RequestKind.SECURITY,
            label=None,
            event="injection",
            outcome="scored",
            score_delta=8,
            ip_hash="bad",
            at=admin.clock.now(),
        )
        await add_request(
            admin,
            bot,
            kind=RequestKind.SECURITY,
            label=None,
            event="x",
            outcome="scored",
            score_delta=0,
            ip_hash="bad",
        )
        out = (await admin.get("/scores/bad")).json()
        assert len(out["events"]) == 1 and out["events"][0]["score_delta"] == 8
        assert out["current_score"] == 0.0  # the live score is the gateway's, kept in Redis
        assert (await admin.get("/scores/unknown")).json() == {
            "ip_hash": "unknown",
            "current_score": 0.0,
            "score": 0.0,
            "state": "clear",
            "hard_points": 0.0,
            "medium_events": 0,
            "good_replies": 0,
            "trusted": False,
            "signals": [],
            "events": [],
        }


class TestOverview:
    async def test_counts_and_spend(self, admin: RealHarness, bot: BotView) -> None:
        now = admin.clock.now()
        for label in ("answered", "answered", "off_topic", "not_in_knowledge"):
            rid = await add_request(admin, bot, label=label, at=now)
            await add_usage(admin, bot, rid, created_at=now)
        await add_request(
            admin,
            bot,
            kind=RequestKind.SECURITY,
            label=None,
            event="verified",
            outcome="ok",
            at=now,
        )
        await add_request(
            admin, bot, kind=RequestKind.SECURITY, label=None, event="x", outcome="blocked", at=now
        )
        await add_request(admin, bot, label="answered", at=now - timedelta(days=3))
        day = (await admin.get("/overview?range=24h")).json()
        assert day["totals"] == {
            "messages": 4,
            "answered": 2,
            "deflected": 1,
            "blocked": 1,
            "verifications": 1,
        }
        assert day["series"][0]["by_label"] == {
            "answered": 2,
            "off_topic": 1,
            "not_in_knowledge": 1,
        }
        week = (await admin.get(f"/overview?range=7d&bot_id={bot.id}")).json()
        assert week["totals"]["messages"] == 5
        assert (await admin.get(f"/overview?bot_id={uuid4()}")).json()["totals"]["messages"] == 0

    async def test_pending_work(self, admin: RealHarness, bot: BotView) -> None:
        async with admin.database.session() as s:
            source = KnowledgeSource(
                bot_id=bot.id, kind=SourceKind.URL, origin="https://x.test", status="failed"
            )
            s.add(source)
            await s.flush()
            s.add(
                KnowledgeChunk(
                    bot_id=bot.id, source_id=source.id, ordinal=0, text="t", state=ItemState.HELD
                )
            )
            s.add(
                Ban(
                    network=ip_network("1.2.3.0/24"),
                    scope=BanScope.INSTALL,
                    kind=BanKind.TEMPORARY,
                    reason="r",
                    starts_at=admin.clock.now(),
                    flagged_for_permanent=True,
                )
            )
            await s.commit()
        pending = (await admin.get("/overview")).json()["pending"]
        assert pending == {"held_items": 1, "permanent_review": 1, "failed_sources": 1}

    async def test_todays_spend_against_the_cap(self, admin: RealHarness, bot: BotView) -> None:
        now = admin.clock.now()
        await add_usage(admin, bot, None, created_at=now, cost_usd=Decimal("0.5"))
        await add_usage(admin, bot, None, created_at=now, cost_usd=Decimal("9"), is_test=True)
        spend = (await admin.get("/overview")).json()["spend"]
        assert spend["today_usd"] == "0.500000"
        assert spend["per_bot"][0]["cap_usd"] == "2.00"


class TestBans:
    async def seed(self, h: RealHarness, bot: BotView) -> dict[str, UUID]:
        now = h.clock.now()
        rows = {
            "active": Ban(
                network=ip_network("10.0.0.1/32"),
                scope=BanScope.INSTALL,
                kind=BanKind.MANUAL,
                reason="a",
                starts_at=now - timedelta(hours=1),
            ),
            "expired": Ban(
                network=ip_network("10.0.0.2/32"),
                scope=BanScope.INSTALL,
                kind=BanKind.TEMPORARY,
                reason="b",
                starts_at=now - timedelta(days=2),
                ends_at=now - timedelta(days=1),
            ),
            "lifted": Ban(
                network=ip_network("10.0.0.3/32"),
                scope=BanScope.BOT,
                bot_id=bot.id,
                kind=BanKind.MANUAL,
                reason="c",
                starts_at=now - timedelta(days=2),
                lifted_at=now - timedelta(days=1),
            ),
            "flagged": Ban(
                network=ip_network("10.0.0.4/32"),
                scope=BanScope.INSTALL,
                kind=BanKind.TEMPORARY,
                reason="d",
                starts_at=now - timedelta(hours=2),
                ends_at=now + timedelta(days=7),
                flagged_for_permanent=True,
                evidence_request_ids=[1, 2],
            ),
        }
        async with h.database.session() as s:
            s.add_all(rows.values())
            await s.commit()
        return {k: v.id for k, v in rows.items()}

    async def test_listing_by_status_and_scope(self, admin: RealHarness, bot: BotView) -> None:
        ids = await self.seed(admin, bot)

        async def reasons(path: str) -> set[str]:
            return {b["reason"] for b in (await admin.get(path)).json()["items"]}

        assert await reasons("/bans") == {"a", "d"}
        assert await reasons("/bans?status=past") == {"b", "c"}
        assert await reasons("/bans?status=all") == {"a", "b", "c", "d"}
        assert await reasons("/bans?status=all&scope=bot") == {"c"}
        assert await reasons(f"/bans?status=all&bot_id={bot.id}") == {"c"}
        flagged = (await admin.get("/bans/permanent-review")).json()["items"]
        assert [b["id"] for b in flagged] == [str(ids["flagged"])]
        assert flagged[0]["evidence_request_ids"] == [1, 2] and flagged[0]["active"] is True


class TestCost:
    async def seed(self, h: RealHarness, bot: BotView) -> None:
        now = h.clock.now()
        for label, cost, session in (
            ("answered", "0.010", "sA"),
            ("answered", "0.020", "sA"),
            ("not_in_knowledge", "0.004", "sB"),
            ("injection", "0.006", "sC"),
            ("off_topic", "0.002", "sD"),
        ):
            rid = await add_request(h, bot, label=label, session_id=session, at=now)
            await add_usage(h, bot, rid, cost_usd=Decimal(cost), created_at=now)
        rid = await add_request(h, bot, label="answered", session_id="sT", at=now)
        await add_usage(h, bot, rid, cost_usd=Decimal("5"), created_at=now, is_test=True)
        await add_usage(h, bot, None, created_at=now, model_name="mystery-model", cost_usd=0)

    async def test_actual_by_every_grouping(self, admin: RealHarness, bot: BotView) -> None:
        await self.seed(admin, bot)
        base = "/cost/actual?group_by="
        by_outcome = {r["key"]: r for r in (await admin.get(base + "outcome")).json()["rows"]}
        assert (
            by_outcome["answered"]["cost_usd"] == "0.030000"
            and by_outcome["answered"]["messages"] == 2
        )
        assert by_outcome["refused"]["cost_usd"] == "0.010000"
        assert by_outcome["deflected"]["cost_usd"] == "0.002000"
        assert "blocked" in by_outcome  # usage with no request row
        by_bot = (await admin.get(base + "bot")).json()["rows"]
        assert by_bot[0]["label"] == bot.name and by_bot[0]["cost_usd"] == "0.042000"
        assert {r["key"] for r in (await admin.get(base + "stage")).json()["rows"]} == {"answer"}
        assert {r["key"] for r in (await admin.get(base + "model")).json()["rows"]} == {
            "gpt-x",
            "mystery-model",
        }
        assert len((await admin.get(base + "day")).json()["rows"]) == 1
        with_tests = (await admin.get(base + "bot&include_tests=true")).json()
        assert with_tests["rows"][0]["cost_usd"] == "5.042000"

    async def test_summary_caps_sessions_and_unpriced(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        await self.seed(admin, bot)
        async with admin.database.session() as s:
            s.add(
                ModelPrice(
                    provider_kind=ProviderKind.OPENAI,
                    model_name="gpt-x",
                    input_per_mtok=1,
                    output_per_mtok=2,
                    source=PriceSource.MANUAL,
                )
            )
            await s.commit()
        data = (await admin.get("/cost/actual?group_by=bot")).json()
        summary = data["summary"]
        assert summary["total_usd"] == "0.042000" and summary["answered_messages"] == 2
        assert summary["cost_per_answered_usd"] == "0.015000"
        assert summary["refusal_share"] == pytest.approx(0.010 / 0.042, abs=1e-6)
        assert summary["abuse_share"] == pytest.approx(0.006 / 0.042, abs=1e-6)
        assert (
            data["top_sessions"][0]["session_id"] == "sA"
            and data["top_sessions"][0]["messages"] == 2
        )
        assert data["unpriced_models"] == ["openai/mystery-model"]
        assert data["cap"][0]["cap_usd"] == "2.00"
        assert "from" in data and "to" in data

    async def test_range_rules(self, admin: RealHarness) -> None:
        assert (
            await admin.get("/cost/actual?group_by=bot&from=2020-01-01T00:00:00Z")
        ).status_code == 400
        assert (
            await admin.get(
                "/cost/actual?group_by=bot&from=2026-12-02T00:00:00Z&to=2026-12-01T00:00:00Z"
            )
        ).status_code == 400

    async def test_empty_data_is_fine(self, admin: RealHarness) -> None:
        data = (await admin.get("/cost/actual?group_by=outcome")).json()
        assert data["rows"] == [] and data["summary"]["total_usd"] == "0"
        assert (
            data["summary"]["cost_per_answered_usd"] is None
            and data["summary"]["refusal_share"] == 0
        )

    async def test_token_averages_prefer_traffic_then_tests(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        empty = (await admin.get("/cost/token-averages")).json()["stages"]
        assert {s["stage"]: s["source"] for s in empty} == {
            "answer": "none",
            "judge": "none",
            "embed_query": "none",
        }
        await add_usage(admin, bot, None, is_test=True, input_tokens=400, output_tokens=40)
        tests = {s["stage"]: s for s in (await admin.get("/cost/token-averages")).json()["stages"]}
        assert tests["answer"]["source"] == "tests" and tests["answer"]["input_tokens"] == 400
        for _ in range(50):
            await add_usage(admin, bot, None, input_tokens=900, output_tokens=90)
        traffic = {
            s["stage"]: s
            for s in (await admin.get(f"/cost/token-averages?bot_id={bot.id}")).json()["stages"]
        }
        assert traffic["answer"]["source"] == "traffic" and traffic["answer"]["input_tokens"] == 900
        assert traffic["answer"]["samples"] == 50 and traffic["judge"]["source"] == "none"

    async def test_token_averages_are_per_model_request(
        self, admin: RealHarness, bot: BotView
    ) -> None:
        """Rows without a model request (guard paths) are left out; tokens are divided by
        the requests behind them, which is what the calculator multiplies back."""
        await add_usage(admin, bot, None, is_test=True, input_tokens=0, model_requests=0)
        await add_usage(
            admin, bot, None, is_test=True, input_tokens=800, output_tokens=80, model_requests=2
        )
        await add_usage(admin, bot, None, is_test=True, input_tokens=400, output_tokens=40)
        stages = {s["stage"]: s for s in (await admin.get("/cost/token-averages")).json()["stages"]}
        answer = stages["answer"]
        assert (answer["samples"], answer["input_tokens"], answer["output_tokens"]) == (2, 400, 40)
        assert answer["model_requests"] == 1.5

    async def test_calculator(self, admin: RealHarness) -> None:
        provider = (
            await admin.post(
                "/providers", json={"name": "p", "kind": "openai", "credentials": {"api_key": "k"}}
            )
        ).json()
        ref = {"provider_id": provider["id"], "model_name": "gpt-x"}
        await admin.put(
            "/prices",
            json={
                "provider_kind": "openai",
                "model_name": "gpt-x",
                "input_per_mtok": "1",
                "output_per_mtok": "2",
            },
        )
        tokens = {"input_tokens": 1000, "output_tokens": 500}
        body: dict[str, Any] = {
            "conversations_per_day": 100,
            "messages_per_conversation": 4,
            "outcome_mix": {"answered": 0.5, "refused": 0.25, "pleasantry": 0.15, "blocked": 0.1},
            "setups": [
                {"label": "both", "models": {"answer": ref, "judge": ref}},
                {"label": "answer only", "models": {"answer": ref}},
                {
                    "label": "unpriced",
                    "models": {"answer": {"provider_id": provider["id"], "model_name": "mystery"}},
                },
                {"label": "nothing", "models": {}},
            ],
            "stage_tokens": {"answer": tokens, "judge": {"input_tokens": 500, "output_tokens": 50}},
            "daily_cap_usd": "1.00",
        }
        out = (await admin.post("/cost/calculator", json=body)).json()["setups"]
        assert [s["label"] for s in out] == ["both", "answer only", "unpriced", "nothing"]
        both, only, unpriced, nothing = out
        # answer call: (1000*1 + 500*2)/1e6 = 0.002; judge: (500*1 + 50*2)/1e6 = 0.0006.
        # Answered and refused messages make the answer call; only answered ones are judged:
        # 0.75 * 0.002 + 0.5 * 0.0006 = 0.0018 per message.
        assert [s["stage"] for s in both["per_stage"]] == ["answer", "judge"]
        assert [s["model_name"] for s in both["per_stage"]] == ["gpt-x", "gpt-x"]
        assert Decimal(both["per_stage"][0]["cost_per_call_usd"]) == Decimal("0.002")
        assert Decimal(both["per_stage"][1]["cost_per_call_usd"]) == Decimal("0.0006")
        assert Decimal(both["cost_per_message_usd"]) == Decimal("0.0018")
        assert Decimal(both["cost_per_conversation_usd"]) == Decimal("0.0072")
        assert Decimal(both["cost_per_day_usd"]) == Decimal("0.72")
        assert Decimal(both["cost_per_month_usd"]) == Decimal("21.6")
        assert both["conversations_per_day_at_cap"] == 138  # floor(1.00 / 0.0072)
        assert [s["share"] for s in both["per_stage"]] == [0.8333, 0.1667]
        assert Decimal(only["cost_per_message_usd"]) == Decimal("0.0015")
        assert [s["stage"] for s in only["per_stage"]] == ["answer"]
        assert unpriced["unpriced"] == ["openai:mystery"]
        assert Decimal(unpriced["cost_per_day_usd"]) == 0
        assert nothing["per_stage"] == [] and nothing["conversations_per_day_at_cap"] is None

        # Two model requests per answer call (an output retry) doubles that stage.
        retried = {**body, "setups": body["setups"][1:2]}
        retried["stage_tokens"] = {
            **body["stage_tokens"],
            "answer": {**tokens, "model_requests": 2},
        }
        twice = (await admin.post("/cost/calculator", json=retried)).json()["setups"][0]
        assert Decimal(twice["cost_per_message_usd"]) == Decimal("0.003")

    async def test_calculator_refuses_unknown_providers(self, admin: RealHarness) -> None:
        ghost = {"provider_id": "00000000-0000-4000-8000-000000000000", "model_name": "m"}
        body = {
            "conversations_per_day": 1,
            "messages_per_conversation": 1,
            "outcome_mix": {"answered": 1, "refused": 0, "pleasantry": 0, "blocked": 0},
            "setups": [{"label": "x", "models": {"answer": ghost}}],
            "stage_tokens": {
                "answer": {"input_tokens": 1, "output_tokens": 1},
                "judge": {"input_tokens": 1, "output_tokens": 1},
            },
        }
        r = await admin.post("/cost/calculator", json=body)
        assert r.status_code == 422 and r.json()["error"]["fields"][0]["path"] == "body.setups"
        for mix in (
            {"answered": 0.5, "refused": 0, "pleasantry": 0, "blocked": 0},
            {"answered": 2, "refused": -1, "pleasantry": 0, "blocked": 0},
        ):
            assert (
                await admin.post("/cost/calculator", json={**body, "outcome_mix": mix})
            ).status_code == 422

    async def test_calculator_zero_traffic_and_no_cap(self, admin: RealHarness) -> None:
        body = {
            "conversations_per_day": 0,
            "messages_per_conversation": 1,
            "outcome_mix": {"answered": 1, "refused": 0, "pleasantry": 0, "blocked": 0},
            "setups": [{"label": "x", "models": {}}],
            "stage_tokens": {
                "answer": {"input_tokens": 0, "output_tokens": 0},
                "judge": {"input_tokens": 0, "output_tokens": 0},
            },
        }
        r = await admin.post("/cost/calculator", json=body)
        assert (
            r.status_code == 200 and r.json()["setups"][0]["conversations_per_day_at_cap"] is None
        )
