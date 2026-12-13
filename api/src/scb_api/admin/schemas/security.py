"""Request log, bans, exemptions and score history."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field, computed_field
from scb_core.abuse import ScoreState

from .common import ApiModel, MoneyOut, Network, ProviderKind, ReplyLabel, StageName


class StageUsageOut(ApiModel):
    """One stage of a message. `provider_kind` is "none" when no model ran (guard
    paths, pleasantries) and "local" for the on-box embedding model."""

    stage: StageName
    provider_kind: ProviderKind | Literal["none", "local"]
    model_name: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    model_requests: int
    tool_calls: int
    cost_usd: MoneyOut
    latency_ms: int
    is_test: bool


class RequestTotals(ApiModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: MoneyOut = Decimal(0)
    latency_ms: int = 0


class RequestRow(ApiModel):
    id: int
    at: datetime
    bot_id: UUID | None
    bot_name: str | None
    session_id: str | None
    ip: str | None
    ip_hash: str
    country: str | None
    kind: Literal["chat", "security"]
    label: ReplyLabel | None
    event: str | None
    message: str | None
    reply: str | None
    outcome: str
    score_delta: int
    details: dict[str, Any]
    usage: list[StageUsageOut]
    totals: RequestTotals


class RequestFilter(ApiModel):
    """Query filters of the requests log."""

    bot_id: UUID | None = None
    kind: Literal["chat", "security"] | None = None
    label: ReplyLabel | None = None
    event: Annotated[str, Field(max_length=100)] | None = None
    event_prefix: Annotated[str, Field(max_length=100)] | None = None
    outcome: Annotated[str, Field(max_length=100)] | None = None
    ip: Annotated[str, Field(max_length=64)] | None = None
    ip_hash: Annotated[str, Field(max_length=128)] | None = None
    session_id: Annotated[str, Field(max_length=128)] | None = None
    country: Annotated[str, Field(min_length=2, max_length=2)] | None = None
    q: Annotated[str, Field(max_length=200)] | None = None
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None
    min_score_delta: Annotated[int, Field(ge=-1000, le=1000)] | None = None


SignalStrengthName = Literal["soft", "medium", "hard"]


class BanSignalOut(ApiModel):
    """One scored event kept as evidence for a ban or a score."""

    event: str
    strength: SignalStrengthName
    points: float
    at: datetime


class SignalSummary(ApiModel):
    """Totals of a signal list, worked out from the list itself."""

    signals: list[BanSignalOut] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def hard_points(self) -> float:
        return round(sum(s.points for s in self.signals if s.strength == "hard"), 2)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def soft_points(self) -> float:
        return round(sum(s.points for s in self.signals if s.strength == "soft"), 2)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def medium_events(self) -> int:
        return sum(1 for s in self.signals if s.strength == "medium")


class BanOut(SignalSummary):
    """A ban, with the reference visitors quote and the signals that led to it."""

    id: UUID
    reference: str
    network: str
    ip_hash: str | None
    scope: Literal["install", "bot"]
    bot_id: UUID | None
    kind: Literal["temporary", "manual", "permanent"]
    reason: str
    starts_at: datetime
    ends_at: datetime | None
    created_by: UUID | None
    flagged_for_permanent: bool
    evidence_request_ids: list[int]
    lifted_at: datetime | None
    active: bool
    false_positive: bool = False  # lifted as a mistake; no longer counts towards escalation
    lift_note: str | None = None


class BanLift(ApiModel):
    """Optional body of a lift. `mistake` marks a false positive and forgives the score."""

    mistake: bool = False
    note: Annotated[str, Field(max_length=500)] | None = None


class BanCreate(ApiModel):
    network: Network
    scope: Literal["install", "bot"] = "install"
    bot_id: UUID | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    duration_hours: Annotated[int, Field(ge=1, le=24 * 3650)] | None = None


class ExemptionOut(ApiModel):
    id: UUID
    network: str
    note: str
    created_by: UUID | None
    created_at: datetime


class ExemptionCreate(ApiModel):
    network: Network
    note: Annotated[str, Field(max_length=300)] = ""


class ScoreHistoryOut(ApiModel):
    """The live score of a network, why it stands where it does, and its scored requests."""

    ip_hash: str
    current_score: float
    state: ScoreState = ScoreState.CLEAR
    hard_points: float = 0
    medium_events: int = 0
    good_replies: int = 0
    trusted: bool = False
    signals: list[BanSignalOut] = Field(default_factory=list)
    events: list[RequestRow]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def score(self) -> float:
        return self.current_score
