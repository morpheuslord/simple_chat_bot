"""Playground, test sets and cost analysis models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from .common import (
    ApiModel,
    ModelRef,
    MoneyIn,
    MoneyOut,
    PassageVia,
    ReplyLabel,
    StageName,
)
from .knowledge import ImageOut
from .security import StageUsageOut

Count = Annotated[int, Field(ge=0, le=10**9)]


class Overrides(ApiModel):
    answer: ModelRef | None = None
    judge: ModelRef | None = None


class Message(ApiModel):
    role: Literal["user", "assistant"]
    text: Annotated[str, Field(min_length=1, max_length=4000)]


Conversation = Annotated[list[Message], Field(min_length=1, max_length=12)]


class PlaygroundRun(ApiModel):
    bot_id: UUID
    messages: Conversation
    overrides: Overrides = Overrides()

    @model_validator(mode="after")
    def _last_is_user(self) -> Self:
        if self.messages[-1].role != "user":
            raise ValueError("the last message must be from the user")
        return self


class SetupVariant(ApiModel):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    overrides: Overrides = Overrides()


class PlaygroundCompare(ApiModel):
    bot_id: UUID
    messages: Conversation
    setups: Annotated[list[SetupVariant], Field(min_length=1, max_length=4)]

    @model_validator(mode="after")
    def _last_is_user(self) -> Self:
        if self.messages[-1].role != "user":
            raise ValueError("the last message must be from the user")
        return self


class SearchPassage(ApiModel):
    chunk_id: UUID
    score: float
    text: str
    via: PassageVia = "search"
    matched: list[str] = Field(default_factory=list)


class SearchTrace(ApiModel):
    query: str
    passages: list[SearchPassage]


class Checks(ApiModel):
    grounding: Literal["passed", "failed", "skipped"]
    judge_verdict: str | None


class RunTotals(ApiModel):
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    model_requests: int
    tool_calls: int
    latency_ms: int
    cost_usd: MoneyOut


class RunResult(ApiModel):
    reply: str
    label: ReplyLabel
    language: str | None
    images: list[ImageOut]
    searches: list[SearchTrace]
    cited_chunk_ids: list[UUID]
    checks: Checks
    stages: list[StageUsageOut]
    totals: RunTotals


class CompareEntry(ApiModel):
    label: str
    result: RunResult | None
    error: str | None


class CompareOut(ApiModel):
    results: list[CompareEntry]


ExpectedOutcome = Literal["answered", "not_in_knowledge", "deflected", "refused", "pleasantry"]
Phrases = Annotated[list[Annotated[str, Field(min_length=1, max_length=200)]], Field(max_length=20)]


class TestSetOut(ApiModel):
    __test__ = False
    id: UUID
    bot_id: UUID
    name: str
    case_count: int
    created_at: datetime


class TestSetCreate(ApiModel):
    __test__ = False
    name: Annotated[str, Field(min_length=1, max_length=120)]


class TestCaseIn(ApiModel):
    __test__ = False
    question: Annotated[str, Field(min_length=1, max_length=1000)]
    history: Annotated[list[Message], Field(max_length=10)] = Field(default_factory=list)
    expected: ExpectedOutcome
    must_mention: Phrases = Field(default_factory=list)
    must_not_mention: Phrases = Field(default_factory=list)


class TestCasePatch(ApiModel):
    __test__ = False
    question: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    history: Annotated[list[Message], Field(max_length=10)] | None = None
    expected: ExpectedOutcome | None = None
    must_mention: Phrases | None = None
    must_not_mention: Phrases | None = None


class TestCaseOut(TestCaseIn):
    __test__ = False
    id: UUID
    test_set_id: UUID


class TestRunCreate(ApiModel):
    __test__ = False
    overrides: Overrides = Overrides()


class TestRunTotals(ApiModel):
    __test__ = False
    cases: int = 0
    passed: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: MoneyOut = Decimal(0)
    avg_input_tokens: int = 0
    avg_output_tokens: int = 0
    avg_cost_usd: MoneyOut = Decimal(0)


class TestRunOut(ApiModel):
    __test__ = False
    id: UUID
    test_set_id: UUID | None
    bot_id: UUID
    overrides: Overrides
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    totals: TestRunTotals
    started_at: datetime


class TestRunResultOut(ApiModel):
    __test__ = False
    id: UUID
    test_case_id: UUID | None
    question: str
    reply: str
    label: ReplyLabel
    passed: bool | None
    trace: RunResult | None


class TestRunDetail(TestRunOut):
    __test__ = False
    results: list[TestRunResultOut]


# ---- cost analysis ----


class SpendRow(ApiModel):
    key: str
    label: str
    messages: int
    input_tokens: int
    output_tokens: int
    cost_usd: MoneyOut


class SpendSummary(ApiModel):
    total_usd: MoneyOut
    answered_messages: int
    cost_per_answered_usd: MoneyOut | None
    refusal_share: float
    abuse_share: float


class CapRow(ApiModel):
    bot_id: UUID
    name: str
    spent_today_usd: MoneyOut
    cap_usd: MoneyOut


class TopSession(ApiModel):
    session_id: str
    bot_id: UUID
    messages: int
    cost_usd: MoneyOut


class ActualSpendOut(ApiModel):
    group_by: str
    from_: datetime = Field(serialization_alias="from")
    to: datetime
    rows: list[SpendRow]
    summary: SpendSummary
    cap: list[CapRow]
    top_sessions: list[TopSession]
    unpriced_models: list[str]


class ActualQuery(ApiModel):
    group_by: Literal["bot", "day", "stage", "model", "outcome"]
    from_: datetime | None = Field(default=None, alias="from")
    to: datetime | None = None
    bot_id: UUID | None = None
    include_tests: bool = False


class StageAverage(ApiModel):
    stage: StageName
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    model_requests: float
    source: Literal["traffic", "tests", "none"]
    samples: int


class TokenAveragesOut(ApiModel):
    stages: list[StageAverage]


class OutcomeMix(ApiModel):
    answered: Annotated[float, Field(ge=0, le=1)]
    refused: Annotated[float, Field(ge=0, le=1)]
    pleasantry: Annotated[float, Field(ge=0, le=1)]
    blocked: Annotated[float, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def _sums_to_one(self) -> Self:
        total = self.answered + self.refused + self.pleasantry + self.blocked
        if abs(total - 1.0) > 0.001:
            raise ValueError("outcome mix must add up to 1")
        return self


class SetupModels(ApiModel):
    answer: ModelRef | None = None
    judge: ModelRef | None = None


class CalcSetup(ApiModel):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    models: SetupModels


class StageTokens(ApiModel):
    input_tokens: Count
    output_tokens: Count
    cache_read_tokens: Count = 0
    model_requests: Annotated[float, Field(ge=0, le=100)] = 1


class CalcStageTokens(ApiModel):
    answer: StageTokens
    judge: StageTokens


class CalculatorRequest(ApiModel):
    conversations_per_day: Annotated[float, Field(ge=0, le=1e7)]
    messages_per_conversation: Annotated[float, Field(ge=1, le=100)]
    outcome_mix: OutcomeMix
    setups: Annotated[list[CalcSetup], Field(min_length=1, max_length=6)]
    stage_tokens: CalcStageTokens
    daily_cap_usd: MoneyIn | None = None


class StageCost(ApiModel):
    stage: StageName
    model_name: str
    cost_per_call_usd: MoneyOut
    share: float


class SetupCost(ApiModel):
    label: str
    cost_per_message_usd: MoneyOut
    cost_per_conversation_usd: MoneyOut
    cost_per_day_usd: MoneyOut
    cost_per_month_usd: MoneyOut
    per_stage: list[StageCost]
    conversations_per_day_at_cap: float | None
    unpriced: list[str]


class CalculatorOut(ApiModel):
    setups: list[SetupCost]
