from __future__ import annotations

import pytest
from scb_core.abuse import (
    AbuseGuard,
    BanService,
    ClientIdentity,
    ExemptionList,
    GatewayPolicy,
    IdentityResolver,
    ScoreKeeper,
    ScoreState,
    ScoringEvent,
    StaticPolicySource,
)
from scb_core.bots import BotConfig
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.testing import BotFactory

RESOLVER = IdentityResolver(b"x" * 32)


@pytest.fixture
def identity() -> ClientIdentity:
    return RESOLVER.resolve(["203.0.113.9"], "ua")


@pytest.fixture
async def parts(
    database: Database, redis_store: RedisStore, clock: FrozenClock
) -> tuple[AbuseGuard, BanService, ExemptionList]:
    policies = StaticPolicySource(GatewayPolicy())
    bans = BanService(database, redis_store, clock, policies, RequestLog(database, clock))
    exemptions = ExemptionList(database, redis_store)
    await bans.rebuild_mirror()
    await exemptions.rebuild_mirror()
    guard = AbuseGuard(
        ScoreKeeper(redis_store, clock), bans, exemptions, policies, redis_store, clock
    )
    return guard, bans, exemptions


async def test_events_accumulate_into_states(
    parts: tuple[AbuseGuard, BanService, ExemptionList], identity: ClientIdentity
) -> None:
    guard, _, _ = parts
    first = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert (first.points, first.state) == (8, ScoreState.CLEAR)
    second = await guard.record(ScoringEvent.HEADER_MISMATCH, identity, None)
    assert second.state is ScoreState.WARNING
    third = await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert third.score == pytest.approx(23)
    assert third.state is ScoreState.THROTTLED
    assert third.ban is None


async def test_throttle_stamps_reverify_after(
    parts: tuple[AbuseGuard, BanService, ExemptionList],
    identity: ClientIdentity,
    clock: FrozenClock,
) -> None:
    guard, _, _ = parts
    assert (await guard.standing(identity, None)).reverify_after is None
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    standing = await guard.standing(identity, None)
    assert standing.state is ScoreState.THROTTLED
    assert standing.reverify_after == pytest.approx(clock.now().timestamp())


async def test_crossing_ban_threshold_imposes_one_ban(
    parts: tuple[AbuseGuard, BanService, ExemptionList], identity: ClientIdentity
) -> None:
    guard, _, _ = parts
    outcomes = [await guard.record(ScoringEvent.TAMPERING, identity, None) for _ in range(5)]
    assert [o.ban is not None for o in outcomes] == [False, False, False, True, True]
    assert outcomes[3].ban == outcomes[4].ban
    assert (await guard.standing(identity, None)).banned


async def test_ban_expires_and_score_decays(
    parts: tuple[AbuseGuard, BanService, ExemptionList],
    identity: ClientIdentity,
    clock: FrozenClock,
) -> None:
    guard, _, _ = parts
    for _ in range(4):
        await guard.record(ScoringEvent.TAMPERING, identity, None)
    clock.advance(3601)
    standing = await guard.standing(identity, None)
    assert not standing.banned
    assert standing.score == pytest.approx(20, rel=0.01)


async def test_zero_point_events_do_not_change_score(
    parts: tuple[AbuseGuard, BanService, ExemptionList],
    identity: ClientIdentity,
    redis_store: RedisStore,
) -> None:
    guard, _, _ = parts
    outcome = await guard.record(ScoringEvent.NOT_IN_KNOWLEDGE, identity, None)
    assert (outcome.points, outcome.score) == (0, 0.0)
    assert await redis_store.client.keys("scb:score:*") == []


async def test_bot_weights_override_defaults(
    parts: tuple[AbuseGuard, BanService, ExemptionList],
    identity: ClientIdentity,
    bot_factory: BotFactory,
) -> None:
    guard, _, _ = parts
    bot = await bot_factory(config=BotConfig(score_weights={"off_topic": 40}))
    outcome = await guard.record(ScoringEvent.OFF_TOPIC, identity, bot)
    assert outcome.points == 40
    assert outcome.state is ScoreState.BAN
    assert outcome.ban is not None


async def test_exempt_networks_are_never_scored_or_banned(
    parts: tuple[AbuseGuard, BanService, ExemptionList], identity: ClientIdentity
) -> None:
    guard, _, exemptions = parts
    await exemptions.add("203.0.113.0/24", "office")
    for _ in range(10):
        outcome = await guard.record(ScoringEvent.TAMPERING, identity, None)
        assert outcome.exempt
        assert outcome.points == 0
    standing = await guard.standing(identity, None)
    assert standing.exempt and not standing.banned and standing.score == 0


async def test_exempt_network_ignores_existing_ban(
    parts: tuple[AbuseGuard, BanService, ExemptionList], identity: ClientIdentity
) -> None:
    guard, bans, exemptions = parts
    await bans.impose_manual("203.0.113.9", "test")
    assert (await guard.standing(identity, None)).banned
    await exemptions.add("203.0.113.9")
    assert not (await guard.standing(identity, None)).banned


async def test_networks_are_scored_separately(
    parts: tuple[AbuseGuard, BanService, ExemptionList], identity: ClientIdentity
) -> None:
    guard, _, _ = parts
    other = RESOLVER.resolve(["203.0.113.10"], "ua")
    for _ in range(4):
        await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert (await guard.standing(other, None)).score == 0
    assert not (await guard.standing(other, None)).banned
