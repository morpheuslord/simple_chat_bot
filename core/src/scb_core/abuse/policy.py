"""Install-wide gateway policy: thresholds, ban escalation, TTLs and limits."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from scb_core.db.models import SettingEntry

if TYPE_CHECKING:
    from scb_core.clock import Clock
    from scb_core.db import Database

logger = logging.getLogger(__name__)


class ScoreState(StrEnum):
    """How an abuse score is treated."""

    CLEAR = "clear"
    WARNING = "warning"
    THROTTLED = "throttled"
    BAN = "ban"


class EnforcementMode(StrEnum):
    """``enforce`` bans; ``monitor`` records who would have been banned and bans no one."""

    ENFORCE = "enforce"
    MONITOR = "monitor"


class GatewayPolicy(BaseModel):
    """Every tunable number the public gateway uses (spec sections 7 and 9).

    Stored as JSON under the ``gateway_policy`` key of the ``settings`` table;
    anything missing falls back to these defaults.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    SETTINGS_KEY: ClassVar[str] = "gateway_policy"

    warn_threshold: int = Field(default=10, ge=1)
    throttle_threshold: int = Field(default=20, ge=1)
    ban_threshold: int = Field(default=35, ge=1)
    score_half_life_s: int = Field(default=3600, ge=60)

    # Graded bans (1.0.0): soft signals alone never ban; see events.SignalStrength.
    enforcement: EnforcementMode = EnforcementMode.ENFORCE
    soft_score_cap: int = Field(default=30, ge=1)
    hard_points_for_ban: int = Field(default=10, ge=1)
    medium_events_for_ban: int = Field(default=4, ge=1)
    signal_window_s: int = Field(default=3600, ge=60)
    trusted_after_replies: int = Field(default=5, ge=1)
    trusted_point_factor: float = Field(default=0.5, ge=0, le=1)

    ban_durations_s: tuple[int, ...] = Field(default=(3600, 86400, 604800), min_length=1)
    permanent_flag_bans: int = Field(default=3, ge=1)
    permanent_flag_window_days: int = Field(default=30, ge=1)

    embed_ticket_ttl_s: int = Field(default=600, ge=30)
    challenge_ttl_s: int = Field(default=120, ge=10)
    session_idle_ttl_s: int = Field(default=600, ge=30)
    session_absolute_ttl_s: int = Field(default=1800, ge=60)

    challenges_per_window: int = Field(default=5, ge=1)
    challenge_window_s: int = Field(default=600, ge=1)
    messages_per_window: int = Field(default=20, ge=1)
    message_window_s: int = Field(default=600, ge=1)
    throttled_message_interval_s: int = Field(default=30, ge=1)
    exempt_rate_multiplier: int = Field(default=5, ge=1)

    max_body_bytes: int = Field(default=2048, ge=64, le=65536)
    turnstile_timeout_s: float = Field(default=5.0, gt=0, le=30)

    @model_validator(mode="before")
    @classmethod
    def _fit_soft_cap(cls, data: object) -> object:
        """Fit a missing soft cap between the throttle and ban thresholds.

        A policy stored before graded bans has no ``soft_score_cap``. With
        thresholds tuned away from the defaults (say throttle 40, ban 60) the
        default cap of 30 would sit below the throttle threshold, the whole
        stored policy would be refused and the gateway would quietly fall back
        to the default thresholds. So a missing cap is placed where it belongs.
        """
        if not isinstance(data, dict) or "soft_score_cap" in data:
            return data
        default_cap = cls.model_fields["soft_score_cap"].default
        throttle = data.get("throttle_threshold", cls.model_fields["throttle_threshold"].default)
        ban = data.get("ban_threshold", cls.model_fields["ban_threshold"].default)
        if not all(type(value) is int for value in (default_cap, throttle, ban)):
            return data  # left for field validation to refuse
        return {**data, "soft_score_cap": max(throttle, min(default_cap, ban - 1))}

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if not self.warn_threshold <= self.throttle_threshold <= self.ban_threshold:
            raise ValueError("thresholds must satisfy warn <= throttle <= ban")
        if self.soft_score_cap < self.throttle_threshold:
            raise ValueError("the soft score cap cannot be below the throttle threshold")
        # Soft signals must never lift a score into the ban range on their own. Only
        # with no throttle band at all (throttle == ban) may the cap sit on the ban line.
        at_ban_line = self.soft_score_cap == self.throttle_threshold == self.ban_threshold
        if self.soft_score_cap >= self.ban_threshold and not at_ban_line:
            raise ValueError("the soft score cap must be below the ban threshold")
        if self.session_idle_ttl_s > self.session_absolute_ttl_s:
            raise ValueError("idle session TTL cannot exceed the absolute TTL")
        if any(seconds <= 0 for seconds in self.ban_durations_s):
            raise ValueError("ban durations must be positive")
        return self

    def state_for(self, score: float) -> ScoreState:
        if score >= self.ban_threshold:
            return ScoreState.BAN
        if score >= self.throttle_threshold:
            return ScoreState.THROTTLED
        if score >= self.warn_threshold:
            return ScoreState.WARNING
        return ScoreState.CLEAR

    def ban_duration(self, prior_bans: int) -> timedelta:
        """Length of the next temporary ban, given how many came before it."""
        index = min(max(prior_bans, 0), len(self.ban_durations_s) - 1)
        return timedelta(seconds=self.ban_durations_s[index])


class PolicySource(Protocol):
    """Anything that can hand out the current gateway policy."""

    async def current(self) -> GatewayPolicy: ...


class StaticPolicySource:
    """A fixed policy; used by tests and as the fallback before settings load."""

    def __init__(self, policy: GatewayPolicy | None = None) -> None:
        self._policy = policy or GatewayPolicy()

    async def current(self) -> GatewayPolicy:
        return self._policy


class GatewayPolicyStore:
    """Reads the policy from the ``settings`` table, cached for a short while.

    A missing or invalid stored value falls back to the defaults (and says
    so in the app log) rather than taking the gateway down.
    """

    def __init__(
        self, database: Database, clock: Clock, cache_for: timedelta = timedelta(seconds=30)
    ) -> None:
        self._database = database
        self._clock = clock
        self._cache_for = cache_for
        self._policy = GatewayPolicy()
        self._loaded_at: datetime | None = None

    async def current(self) -> GatewayPolicy:
        now = self._clock.now()
        if self._loaded_at is not None and now - self._loaded_at < self._cache_for:
            return self._policy
        async with self._database.session() as session:
            row = await session.get(SettingEntry, GatewayPolicy.SETTINGS_KEY)
        try:
            self._policy = GatewayPolicy.model_validate(row.value if row else {})
        except ValidationError:
            logger.warning("stored gateway_policy is invalid; using defaults")
            self._policy = GatewayPolicy()
        self._loaded_at = now
        return self._policy
