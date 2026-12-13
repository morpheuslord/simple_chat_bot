from __future__ import annotations

import asyncio
import ipaddress
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from scb_core.abuse import (
    STRENGTH,
    BanNotFound,
    BanService,
    BanSignal,
    ExemptionList,
    GatewayPolicy,
    IdentityResolver,
    ScoringEvent,
    StaticPolicySource,
)
from scb_core.abuse.bans import load_signals
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import BanKind, BanScope
from scb_core.db.models import Ban
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.testing import BotFactory
from sqlalchemy import select

RESOLVER = IdentityResolver(b"y" * 32)


def ident(ip: str, ua: str = "ua"):  # type: ignore[no-untyped-def]
    return RESOLVER.resolve([ip], ua)


@pytest.fixture
async def bans(database: Database, redis_store: RedisStore, clock: FrozenClock) -> BanService:
    service = BanService(
        database,
        redis_store,
        clock,
        StaticPolicySource(GatewayPolicy()),
        RequestLog(database, clock),
    )
    await service.rebuild_mirror()
    return service


class TestEscalation:
    async def test_durations_escalate_and_flag_for_permanent(
        self, bans: BanService, clock: FrozenClock, database: Database
    ) -> None:
        visitor = ident("198.51.100.20")
        lengths = []
        for _ in range(4):
            ban = await bans.impose_temporary(visitor, "tampering")
            assert ban.ends_at is not None
            lengths.append(ban.ends_at - clock.now())
            clock.advance(ban.ends_at - clock.now() + timedelta(seconds=1))
        assert lengths == [
            timedelta(hours=1),
            timedelta(hours=24),
            timedelta(days=7),
            timedelta(days=7),
        ]
        async with database.session() as session:
            rows = list(await session.scalars(select(Ban).order_by(Ban.starts_at)))
        assert [r.flagged_for_permanent for r in rows] == [False, False, True, True]
        assert all(r.ip_hash == visitor.ip_hash for r in rows)
        assert all(str(r.network) == "198.51.100.20/32" for r in rows)

    async def test_parallel_impositions_share_one_ban(
        self, bans: BanService, database: Database
    ) -> None:
        visitor = ident("198.51.100.25")
        results = await asyncio.gather(*(bans.impose_temporary(visitor, "x") for _ in range(10)))
        assert len({ban.id for ban in results}) == 1
        async with database.session() as session:
            rows = list(await session.scalars(select(Ban)))
        assert len(rows) == 1 and not rows[0].flagged_for_permanent
        assert await bans.check(visitor, None) == results[0]

    async def test_lifted_ban_does_not_stop_a_new_one(self, bans: BanService) -> None:
        visitor = ident("198.51.100.26")
        first = await bans.impose_temporary(visitor, "x")
        await bans.lift(first.id)
        second = await bans.impose_temporary(visitor, "x")
        assert second.id != first.id
        assert await bans.check(visitor, None) == second

    async def test_running_ban_is_returned_not_stacked(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.27")
        first = await bans.impose_temporary(visitor, "x")
        clock.advance(timedelta(minutes=30))
        assert await bans.impose_temporary(visitor, "y") == first

    async def test_old_bans_fall_out_of_the_window(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.21")
        await bans.impose_temporary(visitor, "x")
        clock.advance(timedelta(days=31))
        again = await bans.impose_temporary(visitor, "x")
        assert again.ends_at == clock.now() + timedelta(hours=1)

    async def test_ipv6_bans_cover_the_whole_64(self, bans: BanService) -> None:
        await bans.impose_temporary(ident("2001:db8:1:2::5"), "x")
        assert await bans.check(ident("2001:db8:1:2:abcd::1"), None) is not None
        assert await bans.check(ident("2001:db8:1:3::1"), None) is None

    async def test_evidence_links_recent_security_rows(
        self, bans: BanService, database: Database, clock: FrozenClock
    ) -> None:
        log = RequestLog(database, clock)
        visitor = ident("198.51.100.22")
        ids = [
            await log.security(
                identity=visitor,
                bot=None,
                event=None,
                outcome="reverify",
                score_delta=10,
                details={"reason": "seq"},
            )
            for _ in range(3)
        ]
        ban = await bans.impose_temporary(visitor, "tampering")
        async with database.session() as session:
            row = await session.get(Ban, ban.id)
        assert row is not None
        assert sorted(row.evidence_request_ids) == sorted(i for i in ids if i is not None)


class TestCheck:
    async def test_expired_ban_no_longer_applies(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.30")
        await bans.impose_temporary(visitor, "x")
        assert await bans.check(visitor, None) is not None
        clock.advance(3600)
        assert await bans.check(visitor, None) is None

    async def test_manual_cidr_ban(self, bans: BanService) -> None:
        ban = await bans.impose_manual("10.20.0.0/16", "abuse from range")
        assert ban.kind is BanKind.MANUAL and ban.ends_at is None
        assert await bans.check(ident("10.20.99.1"), None) is not None
        assert await bans.check(ident("10.21.0.1"), None) is None
        assert await bans.check(ident("2001:db8::1"), None) is None

    async def test_non_strict_network_is_normalised(self, bans: BanService) -> None:
        ban = await bans.impose_manual("10.30.1.7/16", "x")
        assert ban.network == "10.30.0.0/16"

    @pytest.mark.parametrize("network", ["", "nope", "10.0.0.0/33", "1.2.3.4/8/1"])
    async def test_invalid_manual_networks(self, bans: BanService, network: str) -> None:
        with pytest.raises(ValueError):
            await bans.impose_manual(network, "x")

    async def test_manual_ban_must_end_in_future(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        with pytest.raises(ValueError):
            await bans.impose_manual("10.0.0.1", "x", ends_at=clock.now())

    async def test_bot_scoped_ban(self, bans: BanService, bot_factory: BotFactory) -> None:
        a = await bot_factory()
        b = await bot_factory()
        ban = await bans.impose_manual("10.40.0.1", "x", bot_id=a.id)
        assert ban.scope is BanScope.BOT
        visitor = ident("10.40.0.1")
        assert await bans.check(visitor, a) is not None
        assert await bans.check(visitor, b) is None
        assert await bans.check(visitor, None) is None

    async def test_lift_applies_immediately_everywhere(
        self, bans: BanService, database: Database, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        other_process = BanService(
            database,
            redis_store,
            clock,
            StaticPolicySource(),
            RequestLog(database, clock),
        )
        visitor = ident("198.51.100.40")
        ban = await bans.impose_temporary(visitor, "x")
        assert await other_process.check(visitor, None) is not None
        await bans.lift(ban.id)
        assert await other_process.check(visitor, None) is None
        assert await bans.check(visitor, None) is None

    async def test_lift_unknown(self, bans: BanService) -> None:
        with pytest.raises(BanNotFound):
            await bans.lift(uuid.uuid4())

    async def test_confirm_permanent(self, bans: BanService, clock: FrozenClock) -> None:
        visitor = ident("198.51.100.41")
        ban = await bans.impose_temporary(visitor, "x")
        permanent = await bans.confirm_permanent(ban.id)
        assert permanent.kind is BanKind.PERMANENT and permanent.ends_at is None
        clock.advance(timedelta(days=365))
        found = await bans.check(visitor, None)
        assert found is not None and found.retry_after_s(clock.now()) is None

    async def test_confirm_unknown_or_lifted(self, bans: BanService) -> None:
        with pytest.raises(BanNotFound):
            await bans.confirm_permanent(uuid.uuid4())
        ban = await bans.impose_manual("10.0.0.9", "x")
        await bans.lift(ban.id)
        with pytest.raises(BanNotFound):
            await bans.confirm_permanent(ban.id)

    async def test_mirror_is_rebuilt_from_postgres(
        self, bans: BanService, redis_store: RedisStore
    ) -> None:
        visitor = ident("198.51.100.42")
        await bans.impose_temporary(visitor, "x")
        await redis_store.client.flushdb()
        assert await bans.check(visitor, None) is None
        await bans.rebuild_mirror()
        assert await bans.check(visitor, None) is not None

    async def test_garbage_in_mirror_is_ignored(
        self, bans: BanService, redis_store: RedisStore
    ) -> None:
        await redis_store.client.hset("scb:bans", "junk", "{not json")
        await redis_store.client.incr("scb:bans:version")
        assert await bans.check(ident("198.51.100.43"), None) is None

    async def test_longest_ban_wins(self, bans: BanService, clock: FrozenClock) -> None:
        visitor = ident("198.51.100.44")
        await bans.impose_temporary(visitor, "x")
        manual = await bans.impose_manual("198.51.100.0/24", "range")
        found = await bans.check(visitor, None)
        assert found is not None and found.id == manual.id


class TestExemptions:
    async def test_add_contains_remove(self, database: Database, redis_store: RedisStore) -> None:
        exemptions = ExemptionList(database, redis_store)
        assert await exemptions.add("192.0.2.0/24", "office") == "192.0.2.0/24"
        assert await exemptions.contains("192.0.2.77")
        assert not await exemptions.contains("192.0.3.1")
        assert not await exemptions.contains("not-an-ip")
        assert await exemptions.remove("192.0.2.0/24")
        assert not await exemptions.contains("192.0.2.77")
        assert not await exemptions.remove("192.0.2.0/24")

    async def test_ipv6_and_duplicates(self, database: Database, redis_store: RedisStore) -> None:
        exemptions = ExemptionList(database, redis_store)
        await exemptions.add("2001:db8:5::/48")
        await exemptions.add("2001:db8:5::/48", "updated note")
        assert await exemptions.contains("2001:db8:5:1::1")
        assert not await exemptions.contains("10.0.0.1")

    async def test_other_processes_see_changes(
        self, database: Database, redis_store: RedisStore
    ) -> None:
        a = ExemptionList(database, redis_store)
        b = ExemptionList(database, redis_store)
        assert not await b.contains("192.0.2.5")
        await a.add("192.0.2.5")
        assert await b.contains("192.0.2.5")

    @pytest.mark.parametrize("network", ["", "x", "300.1.1.1", "10.0.0.0/40"])
    async def test_invalid_networks(
        self, database: Database, redis_store: RedisStore, network: str
    ) -> None:
        with pytest.raises(ValueError):
            await ExemptionList(database, redis_store).add(network)

    def test_ip_network_parsing_matches_identity(self) -> None:
        assert ipaddress.ip_network(RESOLVER.network_of("2001:db8::1")).prefixlen == 64


def signal(event: ScoringEvent, points: float, at: datetime) -> BanSignal:
    return BanSignal(event=event, strength=STRENGTH[event], points=points, at=at)


class TestGradedBans:
    async def test_signals_are_stored_and_read_back(
        self, bans: BanService, database: Database, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.60")
        signals = [
            signal(ScoringEvent.OFF_TOPIC, 1.5, clock.now() - timedelta(minutes=5)),
            signal(ScoringEvent.TAMPERING, 20, clock.now()),
        ]
        ban = await bans.impose_temporary(visitor, "tampering", signals=signals)
        async with database.session() as session:
            row = await session.get(Ban, ban.id)
        assert row is not None
        assert row.signals == [s.model_dump(mode="json") for s in signals]
        assert load_signals(row.signals) == signals
        assert row.false_positive is False and row.lift_note is None

    async def test_bans_without_signals_store_an_empty_list(
        self, bans: BanService, database: Database
    ) -> None:
        ban = await bans.impose_temporary(ident("198.51.100.61"), "x")
        manual = await bans.impose_manual("10.61.0.0/16", "range")
        async with database.session() as session:
            rows = [await session.get(Ban, ban.id), await session.get(Ban, manual.id)]
        assert [r.signals for r in rows if r is not None] == [[], []]

    def test_load_signals_skips_entries_that_no_longer_parse(self) -> None:
        good = signal(ScoringEvent.INJECTION, 8, datetime(2026, 1, 1, tzinfo=UTC))
        raw = [good.model_dump(mode="json"), {"event": "gone"}, "junk"]
        assert load_signals(raw) == [good]

    async def test_lift_returns_ip_hash(self, bans: BanService) -> None:
        visitor = ident("198.51.100.62")
        ban = await bans.impose_temporary(visitor, "x")
        assert await bans.lift(ban.id, mistake=True) == visitor.ip_hash
        manual = await bans.impose_manual("10.62.0.0/16", "range")
        assert await bans.lift(manual.id) is None

    async def test_mistaken_lift_marks_the_row(
        self, bans: BanService, database: Database, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.63")
        for _ in range(2):
            ban = await bans.impose_temporary(visitor, "x")
            await bans.lift(ban.id)
        third = await bans.impose_temporary(visitor, "x")
        assert third.flagged_for_permanent
        await bans.lift(third.id, mistake=True, note="n" * 600)
        async with database.session() as session:
            row = await session.get(Ban, third.id)
        assert row is not None
        assert row.lifted_at == clock.now()
        assert row.false_positive is True
        assert row.flagged_for_permanent is False
        assert row.lift_note == "n" * 500
        assert await bans.check(visitor, None) is None

    async def test_plain_lift_is_not_a_false_positive(
        self, bans: BanService, database: Database
    ) -> None:
        ban = await bans.impose_temporary(ident("198.51.100.64"), "x")
        await bans.lift(ban.id)
        async with database.session() as session:
            row = await session.get(Ban, ban.id)
        assert row is not None and row.false_positive is False and row.lift_note is None

    async def test_mistaken_ban_does_not_escalate_the_next_one(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.65")
        first = await bans.impose_temporary(visitor, "injection")
        await bans.lift(first.id, mistake=True, note="security tester")
        clock.advance(timedelta(minutes=10))
        second = await bans.impose_temporary(visitor, "tampering")
        assert second.ends_at == clock.now() + timedelta(hours=1)

    async def test_mistaken_bans_do_not_count_towards_the_permanent_flag(
        self, bans: BanService, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.66")
        for _ in range(3):
            ban = await bans.impose_temporary(visitor, "x")
            await bans.lift(ban.id, mistake=True)
        clock.advance(timedelta(minutes=1))
        real = [await bans.impose_temporary(visitor, "x")]
        for _ in range(2):
            assert real[-1].ends_at is not None
            clock.advance(real[-1].ends_at - clock.now() + timedelta(seconds=1))
            real.append(await bans.impose_temporary(visitor, "x"))
        assert [b.flagged_for_permanent for b in real] == [False, False, True]

    async def test_marking_an_old_ban_a_mistake_keeps_its_lift_time(
        self, bans: BanService, database: Database, clock: FrozenClock
    ) -> None:
        ban = await bans.impose_temporary(ident("198.51.100.67"), "x")
        await bans.lift(ban.id)
        lifted_at = clock.now()
        clock.advance(timedelta(days=2))
        await bans.lift(ban.id, mistake=True, note="tester")
        async with database.session() as session:
            row = await session.get(Ban, ban.id)
        assert row is not None
        assert (row.lifted_at, row.false_positive, row.lift_note) == (lifted_at, True, "tester")

    async def test_a_mistake_unflags_the_later_ban_it_pushed_over_the_line(
        self, bans: BanService, database: Database, clock: FrozenClock
    ) -> None:
        visitor = ident("198.51.100.68")
        made = []
        for _ in range(3):
            made.append(await bans.impose_temporary(visitor, "x"))
            assert made[-1].ends_at is not None
            clock.advance(made[-1].ends_at - clock.now() + timedelta(seconds=1))
        made.append(await bans.impose_temporary(visitor, "x"))
        assert [b.flagged_for_permanent for b in made] == [False, False, True, True]
        await bans.lift(made[0].id, mistake=True)
        async with database.session() as session:
            rows = {r.id: r for r in await session.scalars(select(Ban))}
        # Without the first ban the third had only two before it (not flagged any more);
        # the fourth still counts three real bans.
        assert [rows[b.id].flagged_for_permanent for b in made] == [False, False, False, True]
        active = await bans.check(visitor, None)
        assert active is not None and active.id == made[3].id and active.flagged_for_permanent
