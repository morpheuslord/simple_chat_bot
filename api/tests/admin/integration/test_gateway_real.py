"""Admin ban, exemption and policy changes against the real gateway services."""

from __future__ import annotations

from datetime import timedelta
from ipaddress import ip_network
from typing import Any
from uuid import uuid4

import pytest
from scb_api.admin.runtime import AdminRuntime
from scb_core.abuse import (
    BanService,
    ClientIdentity,
    ExemptionList,
    GatewayPolicyStore,
    IdentityResolver,
    ScoreKeeper,
    StaticPolicySource,
)
from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import BanKind, BanScope, RequestKind
from scb_core.db.models import Ban, RequestRecord, SettingEntry
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory
from sqlalchemy import select

from .conftest import RealHarness


class Gateway:
    """The gateway's view: its own BanService and ExemptionList on the same Redis."""

    def __init__(self, h: RealHarness, redis: RedisStore) -> None:
        self.resolver = IdentityResolver(h.runtime._keys.derive(AdminRuntime.IP_HASH_LABEL))
        self.bans = BanService(
            h.database, redis, h.clock, StaticPolicySource(), RequestLog(h.database, h.clock)
        )
        self.exempt = ExemptionList(h.database, redis)
        self.scores = ScoreKeeper(redis, h.clock)

    def visitor(self, ip: str) -> ClientIdentity:
        return self.resolver.resolve([ip])


@pytest.fixture
def gateway(real: RealHarness, redis_store: RedisStore) -> Gateway:
    return Gateway(real, redis_store)


class TestManualBans:
    async def test_a_ban_made_in_the_dashboard_blocks_the_visitor(
        self, admin: RealHarness, gateway: Gateway
    ) -> None:
        r = await admin.post(
            "/bans", json={"network": "198.51.100.7", "reason": "scraping", "duration_hours": 2}
        )
        assert r.status_code == 201, r.text
        ban = r.json()
        assert (
            ban["kind"] == "manual"
            and ban["active"] is True
            and ban["network"] == "198.51.100.7/32"
        )
        assert ban["created_by"] == (await admin.get("/auth/me")).json()["admin"]["id"]
        found = await gateway.bans.check(gateway.visitor("198.51.100.7"), None)
        assert found is not None and str(found.id) == ban["id"]
        assert await gateway.bans.check(gateway.visitor("198.51.100.8"), None) is None
        assert found.ends_at is not None
        assert abs((found.ends_at - admin.clock.now()) - timedelta(hours=2)) < timedelta(seconds=5)

    async def test_open_ended_cidr_and_bot_scope(
        self, admin: RealHarness, gateway: Gateway, bot: BotView, bot_factory: BotFactory
    ) -> None:
        other = await bot_factory()
        await admin.post("/bans", json={"network": "203.0.113.0/24", "reason": "net"})
        scoped = await admin.post(
            "/bans",
            json={"network": "192.0.2.9", "reason": "bot", "scope": "bot", "bot_id": str(bot.id)},
        )
        assert scoped.status_code == 201 and scoped.json()["scope"] == "bot"
        assert await gateway.bans.check(gateway.visitor("203.0.113.200"), None) is not None
        assert await gateway.bans.check(gateway.visitor("192.0.2.9"), bot) is not None
        assert await gateway.bans.check(gateway.visitor("192.0.2.9"), other) is None

    @pytest.mark.parametrize(
        "body",
        [
            {"network": "0.0.0.0/0", "reason": "x"},
            {"network": "10.0.0.0/8", "reason": "x"},
            {"network": "2001:db8::/32", "reason": "x"},
            {"network": "not-an-ip", "reason": "x"},
            {"network": "1.2.3.4/33", "reason": "x"},
            {"network": "1.2.3.4", "reason": "x", "scope": "bot"},
            {"network": "1.2.3.4", "reason": "x", "bot_id": "6b0a3a54-75f8-4e45-8d6c-1b2f3a4b5c6d"},
        ],
    )
    async def test_unsafe_bans_are_refused(
        self, admin: RealHarness, gateway: Gateway, body: Any
    ) -> None:
        r = await admin.post("/bans", json=body)
        assert r.status_code == 422, r.text
        async with admin.database.session() as s:
            assert not list(await s.scalars(select(Ban)))

    async def test_lift_unbans_at_once_and_clears_the_score(
        self, admin: RealHarness, gateway: Gateway
    ) -> None:
        ban = (await admin.post("/bans", json={"network": "198.51.100.7", "reason": "x"})).json()
        visitor = gateway.visitor("198.51.100.7")
        await gateway.scores.add(visitor.ip_hash, 50)
        assert (await admin.post(f"/bans/{ban['id']}/lift")).json()["active"] is False
        assert await gateway.bans.check(visitor, None) is None
        assert await gateway.scores.current(visitor.ip_hash) == 0.0
        assert (await admin.post(f"/bans/{uuid4()}/lift")).status_code == 404

    async def test_permanent_review_flow(self, admin: RealHarness, gateway: Gateway) -> None:
        now = admin.clock.now()
        visitor = gateway.visitor("198.51.100.20")
        async with admin.database.session() as s:
            flagged = Ban(
                network=ip_network(visitor.network),
                ip_hash=visitor.ip_hash,
                scope=BanScope.INSTALL,
                kind=BanKind.TEMPORARY,
                reason="auto",
                starts_at=now,
                ends_at=now + timedelta(days=7),
                flagged_for_permanent=True,
            )
            dismissed = Ban(
                network=ip_network("198.51.100.30/32"),
                scope=BanScope.INSTALL,
                kind=BanKind.TEMPORARY,
                reason="auto2",
                starts_at=now,
                ends_at=now + timedelta(days=7),
                flagged_for_permanent=True,
            )
            s.add_all([flagged, dismissed])
            await s.commit()
        await gateway.bans.rebuild_mirror()
        queue = (await admin.get("/bans/permanent-review")).json()["items"]
        assert {b["reason"] for b in queue} == {"auto", "auto2"}
        done = (await admin.post(f"/bans/{flagged.id}/confirm-permanent")).json()
        assert (
            done["kind"] == "permanent"
            and done["ends_at"] is None
            and done["flagged_for_permanent"] is False
        )
        assert done["created_by"] == (await admin.get("/auth/me")).json()["admin"]["id"]
        kept = (await admin.post(f"/bans/{dismissed.id}/dismiss-flag")).json()
        assert kept["flagged_for_permanent"] is False and kept["kind"] == "temporary"
        assert (await admin.get("/bans/permanent-review")).json()["items"] == []
        # the gateway's copy changed too
        ban = await gateway.bans.check(visitor, None)
        assert ban is not None and ban.kind is BanKind.PERMANENT
        other = await gateway.bans.check(gateway.visitor("198.51.100.30"), None)
        assert other is not None and other.flagged_for_permanent is False
        for path in (f"/bans/{uuid4()}/confirm-permanent", f"/bans/{uuid4()}/dismiss-flag"):
            assert (await admin.post(path)).status_code == 404

    async def test_a_lifted_ban_cannot_be_confirmed(self, admin: RealHarness) -> None:
        ban = (await admin.post("/bans", json={"network": "198.51.100.7", "reason": "x"})).json()
        await admin.post(f"/bans/{ban['id']}/lift")
        assert (await admin.post(f"/bans/{ban['id']}/confirm-permanent")).status_code == 404

    async def test_bans_are_audited(self, admin: RealHarness) -> None:
        ban = (await admin.post("/bans", json={"network": "198.51.100.7", "reason": "x"})).json()
        await admin.post(f"/bans/{ban['id']}/lift")
        async with admin.database.session() as s:
            events = list(
                await s.scalars(
                    select(RequestRecord.event).where(RequestRecord.event.like("admin.ban.%"))
                )
            )
        assert events == ["admin.ban.create", "admin.ban.lift"]


class TestExemptions:
    async def test_add_and_remove_reach_the_gateway(
        self, admin: RealHarness, gateway: Gateway
    ) -> None:
        r = await admin.post("/exemptions", json={"network": "192.168.1.0/24", "note": "office"})
        assert r.status_code == 201, r.text
        assert r.json()["network"] == "192.168.1.0/24" and r.json()["note"] == "office"
        assert await gateway.exempt.contains("192.168.1.55")
        assert not await gateway.exempt.contains("192.168.2.55")
        assert (
            await admin.post("/exemptions", json={"network": "192.168.1.0/24"})
        ).status_code == 409
        assert (await admin.delete(f"/exemptions/{r.json()['id']}")).status_code == 204
        assert not await gateway.exempt.contains("192.168.1.55")
        assert (await admin.delete(f"/exemptions/{r.json()['id']}")).status_code == 404

    @pytest.mark.parametrize("network", ["0.0.0.0/0", "8.0.0.0/8", "nope", "::/0"])
    async def test_bad_or_too_wide_networks(self, admin: RealHarness, network: str) -> None:
        assert (
            await admin.post("/exemptions", json={"network": network, "note": "x"})
        ).status_code == 422


class TestScoresAndPolicy:
    async def test_current_score_comes_from_the_gateways_keeper(
        self, admin: RealHarness, gateway: Gateway, bot: BotView
    ) -> None:
        visitor = gateway.visitor("198.51.100.99")
        await gateway.scores.add(visitor.ip_hash, 12)
        async with admin.database.session() as s:
            s.add(
                RequestRecord(
                    kind=RequestKind.SECURITY,
                    ip_hash=visitor.ip_hash,
                    event="injection",
                    outcome="blocked",
                    score_delta=8,
                    bot_id=bot.id,
                    at=admin.clock.now(),
                )
            )
            await s.commit()
        out = (await admin.get(f"/scores/{visitor.ip_hash}")).json()
        assert out["current_score"] == 12.0
        assert [e["event"] for e in out["events"]] == ["injection"]
        # Keep the admin session alive across the hour: it ends after 30 idle minutes.
        for step in (1500, 1500, 600):
            admin.clock.advance(step)
            assert (await admin.get("/auth/me")).status_code == 200
        assert (await admin.get(f"/scores/{visitor.ip_hash}")).json()["current_score"] == 6.0

    async def test_policy_is_stored_in_the_gateways_format(self, admin: RealHarness) -> None:
        async with admin.database.session() as s:
            s.add(
                SettingEntry(
                    key="gateway_policy", value={"embed_ticket_ttl_s": 999, "ban_threshold": 40}
                )
            )
            await s.commit()
        got = (await admin.get("/settings")).json()["gateway_policy"]
        assert got["ban_at"] == 40 and got["warn_at"] == 10 and got["score_half_life_minutes"] == 60
        assert got["ban_escalation_hours"] == [1, 24, 168]
        r = await admin.patch(
            "/settings",
            json={
                "gateway_policy": {
                    "score_half_life_minutes": 30,
                    "warn_at": 5,
                    "throttle_at": 15,
                    "ban_at": 45,
                    "throttle_seconds": 60,
                    "ban_escalation_hours": [2, 48],
                    "permanent_flag_after": 4,
                    "permanent_flag_window_days": 14,
                }
            },
        )
        assert r.status_code == 200, r.text
        async with admin.database.session() as s:
            stored = (await s.get(SettingEntry, "gateway_policy")).value  # type: ignore[union-attr]
        assert stored["embed_ticket_ttl_s"] == 999  # fields the form does not know are kept
        assert stored["score_half_life_s"] == 1800 and stored["ban_durations_s"] == [7200, 172800]
        assert stored["warn_threshold"] == 5 and stored["throttled_message_interval_s"] == 60
        assert stored["permanent_flag_bans"] == 4
        policy = await GatewayPolicyStore(admin.database, admin.clock).current()
        assert (policy.warn_threshold, policy.throttle_threshold, policy.ban_threshold) == (
            5,
            15,
            45,
        )
        assert policy.ban_durations_s == (7200, 172800) and policy.embed_ticket_ttl_s == 999
        assert r.json()["gateway_policy"]["ban_escalation_hours"] == [2, 48]

    async def test_inconsistent_thresholds_are_refused_and_nothing_is_saved(
        self, admin: RealHarness
    ) -> None:
        r = await admin.patch(
            "/settings", json={"gateway_policy": {"warn_at": 50, "throttle_at": 20, "ban_at": 35}}
        )
        assert r.status_code == 422 and r.json()["error"]["fields"]
        async with admin.database.session() as s:
            assert await s.get(SettingEntry, "gateway_policy") is None


async def test_create_admin_app_builds_from_settings_and_cleans_up(
    settings: AppSettings, database: Database, redis_store: RedisStore
) -> None:
    from scb_api.admin import create_admin_app

    app = create_admin_app(settings)
    async with app.router.lifespan_context(app):
        assert any(getattr(r, "path", None) == "/healthz" for r in app.routes)
