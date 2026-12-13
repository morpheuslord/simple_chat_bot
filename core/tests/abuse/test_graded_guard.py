"""The graded ban decision: signal strength, trust credit, soft cap, evidence, monitor mode."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import pytest
from scb_core.abuse import (
    AbuseGuard,
    ActiveBan,
    BanService,
    BanSignal,
    ClientIdentity,
    EnforcementMode,
    ExemptionList,
    GatewayPolicy,
    IdentityResolver,
    ScoreKeeper,
    ScoreState,
    ScoringEvent,
    SignalLog,
    SignalStrength,
    StaticPolicySource,
)
from scb_core.bots import BotView
from scb_core.clock import FrozenClock
from scb_core.db import Database
from scb_core.db.enums import BanScope
from scb_core.db.models import Ban
from scb_core.redis_store import RedisStore
from scb_core.request_log import RequestLog
from scb_core.testing import BotFactory
from sqlalchemy import func, select

RESOLVER = IdentityResolver(b"x" * 32)
SOFT = (ScoringEvent.OFF_TOPIC, ScoringEvent.SENSITIVE, ScoringEvent.RATE_LIMITED)


class SpyBans(BanService):
    """The real BanService, remembering what each automatic ban was given."""

    imposed: list[dict[str, Any]]

    async def impose_temporary(
        self,
        identity: ClientIdentity,
        reason: str,
        bot: BotView | None = None,
        signals: Sequence[BanSignal] = (),
    ) -> ActiveBan:
        self.imposed.append({"reason": reason, "bot": bot, "signals": list(signals)})
        return await super().impose_temporary(identity, reason, bot=bot, signals=signals)


Build = Callable[..., Awaitable[tuple[AbuseGuard, SpyBans]]]


@pytest.fixture
def identity() -> ClientIdentity:
    return RESOLVER.resolve(["203.0.113.9"], "ua")


@pytest.fixture
def build(database: Database, redis_store: RedisStore, clock: FrozenClock) -> Build:
    async def make(**policy: Any) -> tuple[AbuseGuard, SpyBans]:
        policies = StaticPolicySource(GatewayPolicy(**policy))
        bans = SpyBans(database, redis_store, clock, policies, RequestLog(database, clock))
        bans.imposed = []
        exemptions = ExemptionList(database, redis_store)
        await bans.rebuild_mirror()
        await exemptions.rebuild_mirror()
        guard = AbuseGuard(
            ScoreKeeper(redis_store, clock),
            signals=SignalLog(redis_store, clock),
            bans=bans,
            exemptions=exemptions,
            policies=policies,
            store=redis_store,
            clock=clock,
        )
        return guard, bans

    return make


async def ban_count(database: Database) -> int:
    async with database.session() as session:
        return int(await session.scalar(select(func.count()).select_from(Ban)) or 0)


async def fill_with_soft(guard: AbuseGuard, identity: ClientIdentity, n: int = 15) -> None:
    for i in range(n):
        await guard.record(SOFT[i % len(SOFT)], identity, None)


async def test_soft_signals_alone_never_ban(
    build: Build, identity: ClientIdentity, database: Database, clock: FrozenClock
) -> None:
    guard, bans = await build()
    outcomes = []
    for i in range(200):
        outcomes.append(await guard.record(SOFT[i % len(SOFT)], identity, None))
        clock.advance(5)
    assert all(o.ban is None and o.strength is SignalStrength.SOFT for o in outcomes)
    assert max(o.score for o in outcomes) <= 30 + 1e-6
    assert outcomes[-1].state is ScoreState.THROTTLED
    assert bans.imposed == [] and await ban_count(database) == 0
    standing = await guard.standing(identity, None)
    assert (standing.state, standing.banned) == (ScoreState.THROTTLED, False)


async def test_medium_without_enough_evidence_is_held_back(
    build: Build, identity: ClientIdentity, database: Database
) -> None:
    guard, _ = await build()
    await fill_with_soft(guard, identity)
    outcome = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert outcome.score == pytest.approx(38)
    assert (outcome.state, outcome.held_back, outcome.ban) == (ScoreState.THROTTLED, True, None)
    assert await ban_count(database) == 0
    assert (await guard.standing(identity, None)).state is ScoreState.THROTTLED


async def test_hard_evidence_bans_for_the_bot_only_and_carries_signals(
    build: Build, identity: ClientIdentity, bot_factory: BotFactory
) -> None:
    guard, bans = await build()
    bot = await bot_factory()
    other = await bot_factory()
    for i in range(15):
        await guard.record(SOFT[i % len(SOFT)], identity, bot)
    outcome = await guard.record(ScoringEvent.TAMPERING, identity, bot)
    assert outcome.state is ScoreState.BAN
    assert outcome.strength is SignalStrength.HARD
    assert outcome.ban is not None
    assert (outcome.ban.scope, outcome.ban.bot_id) == (BanScope.BOT, bot.id)
    [call] = bans.imposed
    assert call["reason"] == "tampering"
    assert call["bot"] is bot
    signals: list[BanSignal] = call["signals"]
    assert signals[-1].event is ScoringEvent.TAMPERING
    assert signals[-1].strength is SignalStrength.HARD and signals[-1].points == 10
    assert {s.strength for s in signals} == {SignalStrength.SOFT, SignalStrength.HARD}
    assert (await guard.standing(identity, bot)).banned
    assert not (await guard.standing(identity, other)).banned


async def test_enough_medium_events_ban(build: Build, identity: ClientIdentity) -> None:
    guard, bans = await build()
    await fill_with_soft(guard, identity)
    held = [await guard.record(ScoringEvent.INJECTION, identity, None) for _ in range(3)]
    assert all(o.held_back and o.ban is None for o in held)
    fourth = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert not fourth.held_back
    assert fourth.ban is not None and fourth.state is ScoreState.BAN
    medium = [s for s in bans.imposed[0]["signals"] if s.strength is SignalStrength.MEDIUM]
    assert len(medium) == 4


async def test_evidence_outside_the_window_does_not_count(
    build: Build, identity: ClientIdentity, clock: FrozenClock
) -> None:
    guard, _ = await build()
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    clock.advance(3601)
    await fill_with_soft(guard, identity)
    outcome = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert outcome.score >= 35
    assert outcome.held_back and outcome.ban is None
    assert [s.event for s in (await guard.explain(identity.ip_hash)).signals][-1] == (
        ScoringEvent.INJECTION
    )


async def test_trusted_visitors_get_credit_on_soft_and_medium_only(
    build: Build, identity: ClientIdentity
) -> None:
    guard, _ = await build()
    for _ in range(4):
        await guard.record_good(identity, None)
    untrusted = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert (untrusted.points, untrusted.trusted) == (8, False)
    await guard.record_good(identity, None)
    medium = await guard.record(ScoringEvent.INJECTION, identity, None)
    soft = await guard.record(ScoringEvent.OFF_TOPIC, identity, None)
    hard = await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert (medium.points, medium.trusted) == (4, True)
    assert (soft.points, soft.trusted) == (1, True)
    assert (hard.points, hard.trusted) == (10, True)


async def test_good_replies_expire_after_a_day(
    build: Build, identity: ClientIdentity, clock: FrozenClock
) -> None:
    guard, _ = await build()
    for _ in range(5):
        await guard.record_good(identity, None)
    assert (await guard.explain(identity.ip_hash)).trusted
    clock.advance(86401)
    explanation = await guard.explain(identity.ip_hash)
    assert (explanation.good_replies, explanation.trusted) == (0, False)


async def test_exempt_networks_earn_no_good_replies(
    build: Build, identity: ClientIdentity, database: Database, redis_store: RedisStore
) -> None:
    guard, _ = await build()
    await ExemptionList(database, redis_store).add("203.0.113.0/24", "office")
    await guard.record_good(identity, None)
    assert (await guard.explain(identity.ip_hash)).good_replies == 0


async def test_monitor_mode_reports_would_ban_without_banning(
    build: Build,
    identity: ClientIdentity,
    database: Database,
    caplog: pytest.LogCaptureFixture,
) -> None:
    guard, bans = await build(enforcement=EnforcementMode.MONITOR)
    with caplog.at_level(logging.WARNING, logger="scb_core.abuse.guard"):
        outcomes = [await guard.record(ScoringEvent.TAMPERING, identity, None) for _ in range(4)]
    assert [o.would_ban for o in outcomes] == [False, False, False, True]
    assert all(o.ban is None for o in outcomes)
    assert outcomes[-1].state is ScoreState.THROTTLED
    assert bans.imposed == [] and await ban_count(database) == 0
    assert not (await guard.standing(identity, None)).banned
    assert any(
        identity.ip_hash in r.getMessage() and "hard=40" in r.getMessage() for r in caplog.records
    )


async def test_explain_summarises_the_evidence(build: Build, identity: ClientIdentity) -> None:
    guard, _ = await build()
    for _ in range(2):
        await guard.record_good(identity, None)
    await guard.record(ScoringEvent.OFF_TOPIC, identity, None)
    await guard.record(ScoringEvent.INJECTION, identity, None)
    await guard.record(ScoringEvent.HEADER_MISMATCH, identity, None)
    explanation = await guard.explain(identity.ip_hash)
    assert explanation.score == pytest.approx(15)
    assert explanation.state is ScoreState.WARNING
    assert (explanation.hard_points, explanation.medium_events) == (5, 1)
    assert (explanation.good_replies, explanation.trusted) == (2, False)
    assert [s.event for s in explanation.signals] == [
        ScoringEvent.OFF_TOPIC,
        ScoringEvent.INJECTION,
        ScoringEvent.HEADER_MISMATCH,
    ]


async def test_explain_holds_a_score_without_evidence_at_throttled(
    build: Build, identity: ClientIdentity
) -> None:
    guard, _ = await build()
    await fill_with_soft(guard, identity)
    await guard.record(ScoringEvent.INJECTION, identity, None)
    explanation = await guard.explain(identity.ip_hash)
    assert explanation.score >= 35
    assert explanation.state is ScoreState.THROTTLED


async def test_forgive_wipes_score_signals_and_reverify_but_keeps_good_replies(
    build: Build, identity: ClientIdentity
) -> None:
    guard, _ = await build()
    for _ in range(3):
        await guard.record_good(identity, None)
    for _ in range(2):
        await guard.record(ScoringEvent.TAMPERING, identity, None)
    assert (await guard.standing(identity, None)).reverify_after is not None
    await guard.forgive(identity.ip_hash)
    explanation = await guard.explain(identity.ip_hash)
    assert (explanation.score, explanation.signals, explanation.good_replies) == (0.0, [], 3)
    standing = await guard.standing(identity, None)
    assert (standing.score, standing.reverify_after) == (0.0, None)


async def test_soft_flood_at_the_cap_does_not_wash_out_hard_evidence(
    build: Build, identity: ClientIdentity, clock: FrozenClock
) -> None:
    guard, bans = await build()
    await guard.record(ScoringEvent.TAMPERING, identity, None)
    # At the cap every soft event still adds the sliver the score decayed by.
    for i in range(SignalLog.KEEP + 30):
        await guard.record(SOFT[i % len(SOFT)], identity, None)
        clock.advance(5)
    outcome = await guard.record(ScoringEvent.INJECTION, identity, None)
    assert outcome.state is ScoreState.BAN and outcome.ban is not None
    assert bans.imposed[0]["signals"][0].event is ScoringEvent.TAMPERING


async def test_a_soft_event_in_the_ban_range_never_bans(
    build: Build, identity: ClientIdentity, database: Database, bot_factory: BotFactory
) -> None:
    guard, bans = await build()
    bot = await bot_factory()
    first = await guard.record(ScoringEvent.TAMPERING, identity, bot)
    for _ in range(3):
        await guard.record(ScoringEvent.TAMPERING, identity, bot)
    ban = (await guard.standing(identity, bot)).ban
    assert first.ban is None and ban is not None
    await bans.lift(ban.id)  # a plain lift that leaves the score (and evidence) in place
    soft = await guard.record(ScoringEvent.OFF_TOPIC, identity, bot)
    assert soft.score >= 35
    assert (soft.state, soft.held_back, soft.ban) == (ScoreState.THROTTLED, True, None)
    assert len(bans.imposed) == 1 and await ban_count(database) == 1
    hard = await guard.record(ScoringEvent.HEADER_MISMATCH, identity, bot)
    assert hard.ban is not None and hard.ban.id != ban.id
    assert [call["reason"] for call in bans.imposed] == ["tampering", "header_mismatch"]
