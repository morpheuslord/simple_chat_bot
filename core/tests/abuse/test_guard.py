from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from scb_core.abuse.bans import ActiveBan, BanKind, BanScope
from scb_core.abuse.events import ScoringEvent
from scb_core.abuse.guard import AbuseGuard
from scb_core.abuse.identity import ClientIdentity, IdentityResolver
from scb_core.abuse.policy import GatewayPolicy, ScoreState, StaticPolicySource
from scb_core.abuse.scores import ScoreKeeper
from scb_core.bots import BotView
from scb_core.clock import FrozenClock
from scb_core.redis_store import RedisStore


class FakeBans:
    def __init__(self, clock: FrozenClock) -> None:
        self.clock = clock
        self.active: dict[str, ActiveBan] = {}
        self.imposed: list[str] = []

    async def check(self, identity: ClientIdentity, bot: BotView | None) -> ActiveBan | None:
        ban = self.active.get(identity.network)
        if ban and ban.ends_at and ban.ends_at <= self.clock.now():
            return None
        return ban

    async def impose_temporary(self, identity: ClientIdentity, reason: str) -> ActiveBan:
        self.imposed.append(reason)
        ban = ActiveBan(
            id=uuid.uuid4(),
            network=identity.network,
            kind=BanKind.TEMPORARY,
            scope=BanScope.INSTALL,
            ends_at=self.clock.now() + timedelta(hours=1),
        )
        self.active[identity.network] = ban
        return ban


class FakeExemptions:
    def __init__(self, exempt: set[str] | None = None) -> None:
        self.exempt = exempt or set()

    async def contains(self, ip: str) -> bool:
        return ip in self.exempt


@pytest.fixture
def identity() -> ClientIdentity:
    return IdentityResolver(b"x" * 32).resolve(["203.0.113.9"], "ua")


def make_guard(
    redis_store: RedisStore,
    clock: FrozenClock,
    bans: FakeBans,
    exemptions: FakeExemptions | None = None,
) -> AbuseGuard:
    return AbuseGuard(
        ScoreKeeper(redis_store, clock),
        bans,  # type: ignore[arg-type]
        exemptions or FakeExemptions(),  # type: ignore[arg-type]
        StaticPolicySource(GatewayPolicy()),
        redis_store,
        clock,
    )


async def test_events_accumulate_into_states(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    guard = make_guard(redis_store, clock, FakeBans(clock))
    first = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert (first.points, first.state) == (8, ScoreState.CLEAR)
    second = await guard.record(ScoringEvent.HEADER_MISMATCH, identity, None)
    assert second.state is ScoreState.WARNING
    third = await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert third.score == pytest.approx(23)
    assert third.state is ScoreState.THROTTLED
    assert third.ban is None


async def test_throttle_stamps_reverify_after(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    guard = make_guard(redis_store, clock, FakeBans(clock))
    assert (await guard.standing(identity, None)).reverify_after is None
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    standing = await guard.standing(identity, None)
    assert standing.state is ScoreState.THROTTLED
    assert standing.reverify_after == pytest.approx(clock.now().timestamp())


async def test_crossing_ban_threshold_imposes_one_ban(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    bans = FakeBans(clock)
    guard = make_guard(redis_store, clock, bans)
    outcomes = [await guard.record(ScoringEvent.TAMPERING, identity, None) for _ in range(5)]
    assert outcomes[3].state is ScoreState.BAN
    assert outcomes[3].ban is not None
    assert bans.imposed == ["tampering"]
    assert (await guard.standing(identity, None)).banned


async def test_ban_expires_and_score_decays(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    guard = make_guard(redis_store, clock, FakeBans(clock))
    for _ in range(4):
        await guard.record(ScoringEvent.TAMPERING, identity, None)
    clock.advance(3601)
    standing = await guard.standing(identity, None)
    assert not standing.banned
    assert standing.score == pytest.approx(20, rel=0.01)


async def test_zero_point_events_do_not_change_score(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    guard = make_guard(redis_store, clock, FakeBans(clock))
    outcome = await guard.record(ScoringEvent.NOT_IN_KNOWLEDGE, identity, None)
    assert (outcome.points, outcome.score) == (0, 0.0)
    assert await redis_store.client.keys("*") == []


async def test_bot_weights_override_defaults(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    bot = BotView()
    bot.config.score_weights["off_topic"] = 40
    guard = make_guard(redis_store, clock, FakeBans(clock))
    outcome = await guard.record(ScoringEvent.OFF_TOPIC, identity, bot)
    assert outcome.points == 40
    assert outcome.state is ScoreState.BAN


async def test_exempt_networks_are_never_scored_or_banned(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    bans = FakeBans(clock)
    guard = make_guard(redis_store, clock, bans, FakeExemptions({identity.ip}))
    for _ in range(10):
        outcome = await guard.record(ScoringEvent.TAMPERING, identity, None)
        assert outcome.exempt
        assert outcome.points == 0
    standing = await guard.standing(identity, None)
    assert standing.exempt and not standing.banned and standing.score == 0
    assert bans.imposed == []


async def test_networks_are_scored_separately(
    redis_store: RedisStore, clock: FrozenClock, identity: ClientIdentity
) -> None:
    other = IdentityResolver(b"x" * 32).resolve(["203.0.113.10"], "ua")
    guard = make_guard(redis_store, clock, FakeBans(clock))
    for _ in range(4):
        await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert (await guard.standing(other, None)).score == 0
