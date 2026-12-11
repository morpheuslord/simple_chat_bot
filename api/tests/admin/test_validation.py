"""Input validation: unknown fields, absurd sizes, bad ids, hostile values."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from .conftest import Harness

UUID_ROUTES = [
    ("GET", "/bots/{}"),
    ("PATCH", "/bots/{}"),
    ("GET", "/bots/{}/sources"),
    ("GET", "/sources/{}"),
    ("DELETE", "/sources/{}"),
    ("POST", "/sources/{}/reingest"),
    ("GET", "/images/{}/file"),
    ("POST", "/bans/{}/lift"),
    ("DELETE", "/exemptions/{}"),
    ("PATCH", "/providers/{}"),
    ("DELETE", "/prices/{}"),
    ("GET", "/test-runs/{}"),
    ("PATCH", "/admins/{}"),
    ("GET", "/media/{}"),
]


class TestBadIds:
    @pytest.mark.parametrize("method,template", UUID_ROUTES)
    @pytest.mark.parametrize(
        "bad", ["not-a-uuid", "123", "'; DROP TABLE bots;--", "%00", "x" * 500]
    )
    async def test_bad_uuid_is_422(
        self, signed_in: Harness, method: str, template: str, bad: str
    ) -> None:
        r = await signed_in.call(
            method, template.format(bad), json={} if method in ("PATCH", "POST") else None
        )
        assert r.status_code == 422, r.text

    async def test_unknown_uuid_is_404(self, signed_in: Harness) -> None:
        assert (await signed_in.get(f"/bots/{uuid4()}")).status_code == 404

    async def test_request_id_must_be_an_int(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/requests/abc")).status_code == 422


class TestBots:
    async def test_create_and_list(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots",
            json={
                "name": "Sales bot",
                "allowed_origins": ["https://www.Example.com", "https://www.example.com"],
            },
        )
        assert r.status_code == 201
        assert r.json()["allowed_origins"] == ["https://www.example.com"]
        listing = await signed_in.get("/bots")
        assert [b["name"] for b in listing.json()["items"]] == ["Sales bot"]
        assert listing.json()["next_cursor"] is None

    @pytest.mark.parametrize(
        "body",
        [
            {"name": "x", "surprise": 1},
            {"name": ""},
            {"name": "x" * 121},
            {"name": 5},
            {"name": "x", "allowed_origins": ["http://example.com"]},
            {"name": "x", "allowed_origins": ["https://*.com"]},
            {"name": "x", "allowed_origins": ["https://example.com/path"]},
            {"name": "x", "allowed_origins": ["https://example.com:99999x"]},
            {"name": "x", "allowed_origins": ["https://exa mple.com"]},
            {"name": "x", "allowed_origins": ["https://bücher.example"]},
            {"name": "x", "allowed_origins": ["javascript:alert(1)"]},
            {"name": "x", "allowed_origins": [f"https://a{i}.example.com" for i in range(51)]},
            {"name": "x", "allowed_origins": "https://example.com"},
            {"name": "x", "config": {"look": {"colors": {"accent": "red"}}}},
            {"name": "x", "config": {"look": {"bubble_position": "middle"}}},
            {"name": "x", "config": {"look": {"unknown": 1}}},
            {"name": "x", "config": {"limits": {"max_message_chars": 0}}},
            {"name": "x", "config": {"limits": {"max_message_chars": 10**9}}},
            {"name": "x", "config": {"limits": {"daily_spend_cap_usd": "-1"}}},
            {"name": "x", "config": {"limits": {"daily_spend_cap_usd": "abc"}}},
            {"name": "x", "config": {"limits": {"daily_spend_cap_usd": "1e30"}}},
            {"name": "x", "config": {"instructions": "x" * 8001}},
            {"name": "x", "config": {"restricted_topics": ["t"] * 101}},
            {
                "name": "x",
                "config": {"sales": {"cta_links": [{"label": "a", "url": "javascript:x"}]}},
            },
            {
                "name": "x",
                "config": {"models": {"answer": {"provider_id": "nope", "model_name": "m"}}},
            },
            {"name": "x", "config": {"score_weights": {"a": -5}}},
        ],
    )
    async def test_hostile_or_invalid_bodies(self, signed_in: Harness, body: Any) -> None:
        r = await signed_in.post("/bots", json=body)
        assert r.status_code == 422, r.text
        assert r.json()["error"]["code"] == "validation_error"
        assert not signed_in.bots.rows

    async def test_errors_do_not_echo_input(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots", json={"name": "x", "allowed_origins": ["http://SECRET-MARKER.test"]}
        )
        assert r.status_code == 422
        assert "SECRET-MARKER" not in r.text

    async def test_malformed_json(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots", content=b"{not json", headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 422

    async def test_json_array_and_null_bodies(self, signed_in: Harness) -> None:
        for payload in ("[]", "null", '"text"', "5"):
            r = await signed_in.post(
                "/bots", content=payload, headers={"Content-Type": "application/json"}
            )
            assert r.status_code == 422, payload

    async def test_huge_json_body_is_413(self, signed_in: Harness) -> None:
        big = json.dumps({"name": "x", "config": {"instructions": "y" * (2 * 1024 * 1024)}})
        r = await signed_in.post("/bots", content=big, headers={"Content-Type": "application/json"})
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "payload_too_large"

    async def test_patch_passes_only_sent_sections(self, signed_in: Harness) -> None:
        bot = (await signed_in.post("/bots", json={"name": "x"})).json()
        r = await signed_in.patch(
            f"/bots/{bot['id']}", json={"enabled": False, "config": {"look": {"title": "Hi"}}}
        )
        assert r.status_code == 200
        update = signed_in.bots.last_update
        assert update["enabled"] is False and update["name"] is None
        assert list(update["config"]) == ["look"]

    async def test_patch_can_clear_models_with_null(self, signed_in: Harness) -> None:
        bot = (await signed_in.post("/bots", json={"name": "x"})).json()
        await signed_in.patch(f"/bots/{bot['id']}", json={"config": {"models": None}})
        assert signed_in.bots.last_update["config"] == {"models": None}

    def test_patch_accepts_every_config_section(self) -> None:
        # A config field missing from the patch model makes every dashboard save fail
        # with "Extra inputs are not permitted" (this happened to diagrams and cache).
        from scb_api.admin.schemas.bots import BotConfigPatch
        from scb_core.bots import BotConfig

        assert set(BotConfigPatch.model_fields) == set(BotConfig.model_fields)

    async def test_patch_saves_diagrams_and_cache(self, signed_in: Harness) -> None:
        bot = (await signed_in.post("/bots", json={"name": "x"})).json()
        body = {
            "config": {
                "diagrams": False,
                "cache": {
                    "enabled": True,
                    "similarity_threshold": 0.9,
                    "ttl_hours": 24,
                    "max_entries": 100,
                },
            }
        }
        r = await signed_in.patch(f"/bots/{bot['id']}", json=body)
        assert r.status_code == 200, r.text
        assert sorted(signed_in.bots.last_update["config"]) == ["cache", "diagrams"]

    async def test_patch_rejects_unknown_and_wrongly_typed(self, signed_in: Harness) -> None:
        bot = (await signed_in.post("/bots", json={"name": "x"})).json()
        for body in (
            {"public_id": "b_x"},
            {"enabled": "yes please"},
            {"config": {"id": 1}},
            {"name": ""},
        ):
            r = await signed_in.patch(f"/bots/{bot['id']}", json=body)
            assert r.status_code == 422, body


class TestPaging:
    @pytest.mark.parametrize(
        "query",
        ["limit=0", "limit=201", "limit=-1", "limit=abc", "limit=1.5", "cursor=" + "x" * 600],
    )
    async def test_bad_paging(self, signed_in: Harness, query: str) -> None:
        assert (await signed_in.get(f"/bots?{query}")).status_code == 422

    async def test_limit_edges_are_accepted(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/bots?limit=1")).status_code == 200
        assert (await signed_in.get("/bots?limit=200")).status_code == 200


class TestOtherBodies:
    async def test_ban_validation(self, signed_in: Harness) -> None:
        for body in (
            {"network": "1.2.3.4"},
            {"network": "1.2.3.4", "reason": ""},
            {"network": "x", "reason": "r"},
            {"network": "1.2.3.4", "reason": "r", "duration_hours": 0},
            {"network": "1.2.3.4", "reason": "r", "duration_hours": 10**9},
            {"network": "1.2.3.4", "reason": "r", "scope": "galaxy"},
            {"network": "1.2.3.4", "reason": "r", "extra": 1},
        ):
            r = await signed_in.post("/bans", json=body)
            assert r.status_code == 422, body

    async def test_review_decision_limits(self, signed_in: Harness) -> None:
        bot = uuid4()
        item = {"type": "chunk", "id": str(uuid4())}
        for body in (
            {"items": [], "action": "approve"},
            {"items": [item] * 501, "action": "approve"},
            {"items": [item], "action": "delete"},
            {"items": [{"type": "video", "id": str(uuid4())}], "action": "approve"},
            {"items": [{"type": "chunk", "id": "x"}], "action": "approve"},
        ):
            r = await signed_in.post(f"/bots/{bot}/review/decisions", json=body)
            assert r.status_code == 422, body

    async def test_url_source_validation(self, signed_in: Harness) -> None:
        bot = uuid4()
        for body in (
            {"url": "ftp://example.com/x"},
            {"url": "javascript:alert(1)"},
            {"url": "http://a b.com"},
            {"url": "https://example.com", "crawl": {"max_depth": 9}},
            {"url": "https://example.com", "crawl": {"max_pages": 0}},
            {"url": "https://example.com", "crawl": {"max_pages": 501}},
            {"url": "https://example.com/" + "a" * 2100},
        ):
            assert (
                await signed_in.post(f"/bots/{bot}/sources/urls", json=body)
            ).status_code == 422, body

    async def test_url_source_ok(self, signed_in: Harness) -> None:
        bot = uuid4()
        r = await signed_in.post(
            f"/bots/{bot}/sources/urls", json={"url": "https://example.com/docs", "crawl": {}}
        )
        assert r.status_code == 202 and r.json()["kind"] == "crawl"

    async def test_playground_rules(self, signed_in: Harness) -> None:
        bot = str(uuid4())
        msg = {"role": "user", "text": "hi"}
        for body in (
            {"bot_id": bot, "messages": []},
            {"bot_id": bot, "messages": [{"role": "assistant", "text": "hi"}]},
            {"bot_id": bot, "messages": [msg] * 13},
            {"bot_id": bot, "messages": [{"role": "system", "text": "x"}]},
            {"bot_id": bot, "messages": [{"role": "user", "text": "x" * 4001}]},
            {
                "bot_id": bot,
                "messages": [msg],
                "overrides": {"answer": {"provider_id": "x", "model_name": "m"}},
            },
        ):
            assert (await signed_in.post("/playground/run", json=body)).status_code == 422, body

    async def test_compare_allows_at_most_four_setups(self, signed_in: Harness) -> None:
        bot = str(uuid4())
        setups = [{"label": f"s{i}"} for i in range(5)]
        body = {"bot_id": bot, "messages": [{"role": "user", "text": "hi"}], "setups": setups}
        assert (await signed_in.post("/playground/compare", json=body)).status_code == 422
        body["setups"] = []
        assert (await signed_in.post("/playground/compare", json=body)).status_code == 422

    async def test_calculator_rules(self, signed_in: Harness) -> None:
        tokens = {"input_tokens": 1000, "output_tokens": 100}
        base = {
            "conversations_per_day": 100,
            "messages_per_conversation": 4,
            "outcome_mix": {"answered": 0.7, "refused": 0.1, "pleasantry": 0.1, "blocked": 0.1},
            "setups": [{"label": "a", "models": {}}],
            "stage_tokens": {"answer": tokens, "judge": tokens},
        }
        patch: dict[str, Any]
        for patch in (
            {"outcome_mix": {"answered": 0.5, "refused": 0.1, "pleasantry": 0.1, "blocked": 0.1}},
            {"outcome_mix": {"answered": 2, "refused": -1, "pleasantry": 0, "blocked": 0}},
            {"conversations_per_day": -1},
            {"conversations_per_day": 1e12},
            {"messages_per_conversation": 0},
            {"setups": []},
            {"setups": [{"label": "a", "models": {}}] * 7},
            {"stage_tokens": {"answer": tokens}},
        ):
            r = await signed_in.post("/cost/calculator", json={**base, **patch})
            assert r.status_code == 422, patch

    async def test_cost_actual_requires_group_by(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/cost/actual")).status_code == 422
        assert (await signed_in.get("/cost/actual?group_by=planet")).status_code == 422

    async def test_overview_range(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/overview?range=1y")).status_code == 422

    async def test_test_case_rules(self, signed_in: Harness) -> None:
        sid = uuid4()
        for body in (
            {"question": "", "expected": "answered"},
            {"question": "q", "expected": "maybe"},
            {"question": "q", "expected": "answered", "must_mention": ["x"] * 21},
            {
                "question": "q",
                "expected": "answered",
                "history": [{"role": "user", "text": "a"}] * 11,
            },
        ):
            assert (
                await signed_in.post(f"/test-sets/{sid}/cases", json=body)
            ).status_code == 422, body

    async def test_settings_rejects_environment_and_nonsense(self, signed_in: Harness) -> None:
        for body in (
            {"environment": {"chat_domain": "evil.test"}},
            {"gateway_policy": {"ban_at": 0}},
            {"answer_mode": "three_pass"},
            {"test_spend_cap_usd": "-3"},
        ):
            assert (await signed_in.patch("/settings", json=body)).status_code == 422, body

    async def test_request_filters(self, signed_in: Harness) -> None:
        for q in (
            "kind=other",
            "label=cheerful",
            "bot_id=x",
            "from=yesterday",
            "country=USA",
            "min_score_delta=99999",
        ):
            assert (await signed_in.get(f"/requests?{q}")).status_code == 422, q

    async def test_price_rules(self, signed_in: Harness) -> None:
        for body in (
            {"provider_kind": "openai", "model_name": "m"},
            {
                "provider_kind": "skynet",
                "model_name": "m",
                "input_per_mtok": "1",
                "output_per_mtok": "1",
            },
            {
                "provider_kind": "openai",
                "model_name": "m",
                "input_per_mtok": "-1",
                "output_per_mtok": "1",
            },
            {
                "provider_kind": "openai",
                "model_name": "m",
                "input_per_mtok": "1.1234567",
                "output_per_mtok": "1",
            },
        ):
            assert (await signed_in.put("/prices", json=body)).status_code == 422, body
