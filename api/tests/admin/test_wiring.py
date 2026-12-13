"""Handlers pass the right arguments to services and serialise what they return."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from scb_api.admin.schemas.common import Page
from scb_api.admin.schemas.lab import ActualSpendOut, SpendSummary
from scb_api.admin.schemas.providers import (
    OverviewOut,
    OverviewPending,
    OverviewSpend,
    OverviewTotals,
)
from scb_api.admin.schemas.security import BanOut, RequestRow

from .conftest import Harness

NOW = datetime(2026, 12, 9, tzinfo=UTC)


def ban(**over: Any) -> BanOut:
    base = dict(
        id=uuid4(),
        reference="B-00000000",
        network="1.2.3.0/24",
        ip_hash=None,
        scope="install",
        bot_id=None,
        kind="manual",
        reason="r",
        starts_at=NOW,
        ends_at=None,
        created_by=None,
        flagged_for_permanent=False,
        evidence_request_ids=[],
        lifted_at=None,
        active=True,
    )
    return BanOut(**{**base, **over})


async def test_request_filters_reach_the_service(signed_in: Harness) -> None:
    svc = signed_in.stubs["request_log"]
    svc.list.return_value = Page[RequestRow](items=[])
    bot = uuid4()
    r = await signed_in.get(
        f"/requests?bot_id={bot}&kind=security&event_prefix=admin.&country=DE"
        "&from=2026-12-01T00:00:00Z&limit=5"
    )
    assert r.status_code == 200 and r.json() == {"items": [], "next_cursor": None}
    flt, page = svc.list.call_args.args
    assert flt.bot_id == bot and flt.kind == "security" and flt.event_prefix == "admin."
    assert flt.country == "DE" and flt.from_ == datetime(2026, 12, 1, tzinfo=UTC)
    assert page.limit == 5


async def test_manual_ban_records_who_did_it(signed_in: Harness) -> None:
    svc = signed_in.stubs["bans"]
    svc.create_manual.return_value = ban()
    r = await signed_in.post("/bans", json={"network": "1.2.3.0/24", "reason": "abuse"})
    assert r.status_code == 201
    body, admin_id = svc.create_manual.call_args.args
    assert admin_id == next(iter(signed_in.directory.rows)) and body.scope == "install"
    assert signed_in.audit.events[-1]["event"] == "admin.ban.create"


async def test_ban_listing_defaults_to_active(signed_in: Harness) -> None:
    svc = signed_in.stubs["bans"]
    svc.list_bans.return_value = Page[BanOut](items=[ban()])
    r = await signed_in.get("/bans")
    assert r.status_code == 200 and r.json()["items"][0]["network"] == "1.2.3.0/24"
    assert svc.list_bans.call_args.args[0] == "active"


async def test_cost_actual_serialises_from_with_its_wire_name(signed_in: Harness) -> None:
    svc = signed_in.stubs["cost"]
    svc.actual.return_value = ActualSpendOut(
        group_by="day",
        from_=NOW,
        to=NOW,
        rows=[],
        summary=SpendSummary(
            total_usd=Decimal("0.0012"),
            answered_messages=0,
            cost_per_answered_usd=None,
            refusal_share=0,
            abuse_share=0,
        ),
        cap=[],
        top_sessions=[],
        unpriced_models=[],
    )
    r = await signed_in.get("/cost/actual?group_by=day&from=2026-12-01T00:00:00Z")
    assert r.status_code == 200
    data = r.json()
    assert "from" in data and "from_" not in data
    assert data["summary"]["total_usd"] == "0.0012"  # decimals travel as strings
    assert svc.actual.call_args.args[0].from_ == datetime(2026, 12, 1, tzinfo=UTC)


async def test_overview_passes_range_and_bot(signed_in: Harness) -> None:
    svc = signed_in.stubs["overview"]
    svc.overview.return_value = OverviewOut(
        range="7d",
        series=[],
        totals=OverviewTotals(messages=0, answered=0, deflected=0, blocked=0, verifications=0),
        spend=OverviewSpend(today_usd=Decimal(0), per_bot=[]),
        pending=OverviewPending(held_items=0, permanent_review=0, failed_sources=0),
    )
    bot = uuid4()
    r = await signed_in.get(f"/overview?range=7d&bot_id={bot}")
    assert r.status_code == 200
    assert svc.overview.call_args.args == ("7d", bot)


async def test_service_errors_become_envelopes(signed_in: Harness) -> None:
    r = await signed_in.get(f"/bots/{uuid4()}")
    assert r.status_code == 404
    body = r.json()
    assert set(body) == {"error", "request_id"} and body["error"]["code"] == "not_found"


async def test_unexpected_exceptions_do_not_leak_details(signed_in: Harness) -> None:
    svc = signed_in.stubs["settings"]
    svc.get.side_effect = RuntimeError("password=hunter2 at /srv/secret/path")
    r = await signed_in.get("/settings")
    assert r.status_code == 500
    assert "hunter2" not in r.text and "/srv" not in r.text
    assert r.json()["error"]["code"] == "internal_error"


async def test_image_responses_are_locked_down(signed_in: Harness) -> None:
    async def serve(media_id: UUID) -> tuple[bytes, str]:
        return b"\x89PNG....", "text/html"  # a hostile mime type must not be echoed

    signed_in.bots.read_media = serve  # type: ignore[method-assign]
    r = await signed_in.get(f"/media/{uuid4()}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
