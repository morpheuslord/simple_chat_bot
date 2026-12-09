"""The abuse guard: turns events into scores, throttling and bans."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict

from scb_core.abuse.bans import ActiveBan
from scb_core.abuse.events import ScoreWeights, ScoringEvent
from scb_core.abuse.policy import GatewayPolicy, PolicySource, ScoreState

if TYPE_CHECKING:
    from scb_core.abuse.bans import BanService
    from scb_core.abuse.exemptions import ExemptionList
    from scb_core.abuse.identity import ClientIdentity
    from scb_core.abuse.scores import ScoreKeeper
    from scb_core.bots import BotView
    from scb_core.clock import Clock
    from scb_core.redis_store import RedisStore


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
    """What recording one event did."""

    model_config = ConfigDict(frozen=True)

    event: ScoringEvent
    points: int
    score: float
    state: ScoreState
    exempt: bool
    ban: ActiveBan | None = None


class AbuseGuard:
    """Scores events per network and acts on the thresholds.

    Exempt networks are never scored or banned. Crossing the throttle
    threshold stamps a per-network ``reverify_after`` time so every session
    created before it must verify again. Crossing the ban threshold imposes
    a temporary ban through the BanService.
    """

    def __init__(
        self,
        scores: ScoreKeeper,
        bans: BanService,
        exemptions: ExemptionList,
        policies: PolicySource,
        store: RedisStore,
        clock: Clock,
    ) -> None:
        self._scores = scores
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
        return Standing(
            score=score,
            state=policy.state_for(score),
            exempt=False,
            ban=await self._bans.check(identity, bot),
            reverify_after=await self._reverify_after(identity.ip_hash),
        )

    async def record(
        self, event: ScoringEvent, identity: ClientIdentity, bot: BotView | None
    ) -> GuardOutcome:
        if await self._exemptions.contains(identity.ip):
            return GuardOutcome(
                event=event, points=0, score=0.0, state=ScoreState.CLEAR, exempt=True
            )
        policy = await self._policies.current()
        points = ScoreWeights(bot.config.score_weights if bot else None).points(event)
        if points == 0:
            score = await self._scores.current(identity.ip_hash, policy.score_half_life_s)
        else:
            score = await self._scores.add(identity.ip_hash, points, policy.score_half_life_s)
        state = policy.state_for(score)
        ban: ActiveBan | None = None
        if points and state in (ScoreState.THROTTLED, ScoreState.BAN):
            await self._force_reverify(identity.ip_hash, policy)
        if points and state is ScoreState.BAN:
            ban = await self._bans.check(identity, bot)
            if ban is None:
                ban = await self._bans.impose_temporary(identity, reason=event.value)
        return GuardOutcome(
            event=event, points=points, score=score, state=state, exempt=False, ban=ban
        )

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
