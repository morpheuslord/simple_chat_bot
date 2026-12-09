"""Request log, bans, exemptions and score history."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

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


class BanOut(ApiModel):
    id: UUID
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
    ip_hash: str
    current_score: float
    events: list[RequestRow]
