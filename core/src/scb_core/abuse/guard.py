"""The abuse guard: turns events into scores, throttling and bans."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from scb_core.abuse.bans import ActiveBan
from scb_core.abuse.events import (
    STRENGTH,
    BanSignal,
    EventWeights,
    ScoringEvent,
    SignalStrength,
)
from scb_core.abuse.policy import EnforcementMode, GatewayPolicy, PolicySource, ScoreState

if TYPE_CHECKING:
    from collections.abc import Sequence

    from scb_core.abuse.bans import BanService
    from scb_core.abuse.exemptions import ExemptionList
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.abuse.scores import ScoreKeeper
    from scb_core.abuse.signals import SignalLog
    from scb_core.bots import BotView
    from scb_core.clock import Clock
    from scb_core.redis_store import RedisStore

logger = logging.getLogger(__name__)


class Standing(BaseModel):
    """Where a visitor stands before their request is handled."""

    model_config = ConfigDict(frozen=True)

    score: float
    state: ScoreState
    exempt: bool
    ban: ActiveBan | None = None
    reverify_after: float | None = None

    @property
    def banned(self) -> bool:
        return self.ban is not None


class GuardOutcome(BaseModel):
    """What recording one event did.

    ``points`` are the points actually added (after trust credit and the soft
    cap). ``held_back`` means the score alone would have banned but the
    evidence did not (soft signals only, or too little hard/medium evidence),
    so the visitor is held at THROTTLED. ``would_ban`` means a ban was due
    but the policy is in monitor mode.
    """

    model_config = ConfigDict(frozen=True)

    event: ScoringEvent
    points: float
    score: float
    state: ScoreState
    exempt: bool
    strength: SignalStrength
    ban: ActiveBan | None = None
    held_back: bool = False
    would_ban: bool = False
    trusted: bool = False


class ScoreExplanation(BaseModel):
    """Why a network stands where it does: its score and the evidence behind it."""

    model_config = ConfigDict(frozen=True)

    score: float
    state: ScoreState
    hard_points: float
    medium_events: int
    good_replies: int
    trusted: bool
    signals: list[BanSignal]


class _Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    hard_points: float
    medium_events: int

    @classmethod
    def of(cls, signals: Sequence[BanSignal]) -> _Evidence:
        return cls(
            hard_points=sum(s.points for s in signals if s.strength is SignalStrength.HARD),
            medium_events=sum(
                1 for s in signals if s.strength is SignalStrength.MEDIUM and s.points > 0
            ),
        )

    def enough(self, policy: GatewayPolicy) -> bool:
        return (
            self.hard_points >= policy.hard_points_for_ban
            or self.medium_events >= policy.medium_events_for_ban
        )


class AbuseGuard:
    """Scores events per network and acts on the thresholds, by signal strength.

    Exempt networks are never scored or banned. Every scored event becomes a
    ``BanSignal`` (soft, medium or hard) kept as evidence. Visitors with enough
    normal replies lately get trust credit on soft and medium points. Soft
    points can raise the score only up to ``soft_score_cap``, so they can warn
    and throttle but never ban. Crossing the throttle threshold stamps a
    per-network ``reverify_after`` time so every session created before it
    must verify again. A hard or medium event in the ban range bans (scoped
    to the bot; a soft event never does) only with hard evidence: enough
    hard points or enough medium events in the signal window; otherwise the
    visitor is held at THROTTLED. In monitor mode a due ban is logged and
    reported as ``would_ban`` instead.
    """

    def __init__(
        self,
        scores: ScoreKeeper,
        signals: SignalLog,
        bans: BanService,
        exemptions: ExemptionList,
        policies: PolicySource,
        store: RedisStore,
        clock: Clock,
    ) -> None:
        self._scores = scores
        self._signals = signals
        self._bans = bans
        self._exemptions = exemptions
        self._policies = policies
        self._store = store
        self._clock = clock

    async def standing(self, identity: ClientIdentity, bot: BotView | None) -> Standing:
        if await self._exemptions.contains(identity.ip):
            return Standing(score=0.0, state=ScoreState.CLEAR, exempt=True)
        policy = await self._policies.current()
        score = await self._scores.current(identity.ip_hash, policy.score_half_life_s)
        ban = await self._bans.check(identity, bot)
        state = policy.state_for(score)
        if state is ScoreState.BAN and ban is None:
            state = ScoreState.THROTTLED
        return Standing(
            score=score,
            state=state,
            exempt=False,
            ban=ban,
            reverify_after=await self._reverify_after(identity.ip_hash),
        )

    async def record(
        self, event: ScoringEvent, identity: ClientIdentity, bot: BotView | None
    ) -> GuardOutcome:
        strength = STRENGTH[event]
        if await self._exemptions.contains(identity.ip):
            return GuardOutcome(
                event=event,
                points=0.0,
                score=0.0,
                state=ScoreState.CLEAR,
                exempt=True,
                strength=strength,
            )
        policy = await self._policies.current()
        ip_hash = identity.ip_hash
        trusted = await self._signals.good_replies(ip_hash) >= policy.trusted_after_replies
        wanted = float(EventWeights(bot.config.score_weights if bot else None).points(event))
        if trusted and strength is not SignalStrength.HARD:
            wanted *= policy.trusted_point_factor
        if wanted <= 0:
            score = await self._scores.current(ip_hash, policy.score_half_life_s)
            return GuardOutcome(
                event=event,
                points=0.0,
                score=score,
                state=self._held(policy.state_for(score)),
                exempt=False,
                strength=strength,
                trusted=trusted,
            )
        cap = policy.soft_score_cap if strength is SignalStrength.SOFT else None
        score, points = await self._scores.add_capped(
            ip_hash, wanted, cap, policy.score_half_life_s
        )
        if points > 0:
            signal = BanSignal(event=event, strength=strength, points=points, at=self._clock.now())
            await self._signals.push(ip_hash, signal, policy.signal_window_s)
        due = policy.state_for(score - points + wanted) is ScoreState.BAN
        state = policy.state_for(score)
        ban: ActiveBan | None = None
        held_back = would_ban = False
        if state is ScoreState.BAN and strength is SignalStrength.SOFT:
            # The score was already in the ban range (or the cap sits on the ban
            # line): a soft event is never what bans, and never the ban's reason.
            state, held_back = ScoreState.THROTTLED, True
        elif state is ScoreState.BAN:
            recent = await self._signals.recent(ip_hash, policy.signal_window_s)
            if not _Evidence.of(recent).enough(policy):
                state, held_back = ScoreState.THROTTLED, True
            elif policy.enforcement is EnforcementMode.MONITOR:
                state, would_ban = ScoreState.THROTTLED, True
                logger.warning("monitor mode: would ban network %s (%s)", ip_hash, _summary(recent))
            else:
                ban = await self._bans.check(identity, bot)
                if ban is None:
                    ban = await self._bans.impose_temporary(
                        identity, reason=event.value, bot=bot, signals=recent
                    )
        elif due:
            held_back = True
        if (points > 0 or held_back) and state in (ScoreState.THROTTLED, ScoreState.BAN):
            await self._force_reverify(ip_hash, policy)
        return GuardOutcome(
            event=event,
            points=points,
            score=score,
            state=state,
            exempt=False,
            strength=strength,
            ban=ban,
            held_back=held_back,
            would_ban=would_ban,
            trusted=trusted,
        )

    async def record_good(self, identity: ClientIdentity, bot: BotView | None) -> None:
        """Count one normal answered reply towards trust credit (not for exempt networks)."""
        del bot  # trust is per network, across bots
        if await self._exemptions.contains(identity.ip):
            return
        await self._signals.add_good(identity.ip_hash)

    async def explain(self, ip_hash: str) -> ScoreExplanation:
        """The score of a network and the evidence behind it (for the admin)."""
        policy = await self._policies.current()
        score = await self._scores.current(ip_hash, policy.score_half_life_s)
        recent = await self._signals.recent(ip_hash, policy.signal_window_s)
        good = await self._signals.good_replies(ip_hash)
        evidence = _Evidence.of(recent)
        state = policy.state_for(score)
        if state is ScoreState.BAN and not evidence.enough(policy):
            state = ScoreState.THROTTLED
        return ScoreExplanation(
            score=score,
            state=state,
            hard_points=evidence.hard_points,
            medium_events=evidence.medium_events,
            good_replies=good,
            trusted=good >= policy.trusted_after_replies,
            signals=recent,
        )

    async def forgive(self, ip_hash: str) -> None:
        """Wipe score, signals and the re-verify stamp (a ban lifted as a mistake).

        The good-reply count stays: those replies were genuinely good.
        """
        await self._scores.clear(ip_hash)
        await self._signals.clear(ip_hash)
        await self._store.client.delete(self._reverify_key(ip_hash))

    @staticmethod
    def _held(state: ScoreState) -> ScoreState:
        return ScoreState.THROTTLED if state is ScoreState.BAN else state

    async def _force_reverify(self, ip_hash: str, policy: GatewayPolicy) -> None:
        await self._store.client.set(
            self._reverify_key(ip_hash),
            repr(self._clock.now().timestamp()),
            ex=policy.session_absolute_ttl_s,
        )

    async def _reverify_after(self, ip_hash: str) -> float | None:
        raw = await self._store.client.get(self._reverify_key(ip_hash))
        return float(raw) if raw is not None else None

    def _reverify_key(self, ip_hash: str) -> str:
        return self._store.key("reverify_after", ip_hash)


def _summary(signals: Sequence[BanSignal]) -> str:
    totals: dict[SignalStrength, float] = dict.fromkeys(SignalStrength, 0.0)
    for signal in signals:
        totals[signal.strength] += signal.points
    events = ", ".join(sorted({signal.event.value for signal in signals}))
    parts = " ".join(f"{strength.value}={totals[strength]:g}" for strength in SignalStrength)
    return f"{parts}; events: {events or 'none'}"
