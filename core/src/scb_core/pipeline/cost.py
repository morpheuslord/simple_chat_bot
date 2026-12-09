"""Cost calculator for the dashboard (spec section 12.4). Pure computation."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from scb_core.db.enums import ProviderKind, UsageStage
from scb_core.llm.prices import PriceBook, TokenCounts
from scb_core.llm.usage import StageUsageRecord

# Generous upper bounds keep every result inside the decimal precision used below.
TokenAverage = Field(ge=0, le=10**9, allow_inf_nan=False)
Share = Field(ge=0, le=1, allow_inf_nan=False)


class AverageSource(StrEnum):
    TRAFFIC = "traffic"
    TEST_RUNS = "test_runs"
    TYPED = "typed"


class CallAverages(BaseModel):
    """Average tokens of one model request at a stage, and requests per stage run.

    A stage run is one answer call or one judge review; with output retries
    it can make more than one model request.
    """

    model_config = ConfigDict(frozen=True)

    input_tokens: Decimal = TokenAverage
    output_tokens: Decimal = TokenAverage
    cache_read_tokens: Decimal = Field(default=Decimal(0), ge=0, le=10**9, allow_inf_nan=False)
    cache_write_tokens: Decimal = Field(default=Decimal(0), ge=0, le=10**9, allow_inf_nan=False)
    model_requests: Decimal = Field(default=Decimal(1), ge=0, le=100, allow_inf_nan=False)


class StageAverages(BaseModel):
    """Per-call averages for both stages plus how often the judge runs.

    `judge_rate` is the share of answered messages that went to the judge.
    `samples` is how many answer calls the averages came from.
    """

    model_config = ConfigDict(frozen=True)

    answer: CallAverages
    judge: CallAverages
    judge_rate: Decimal = Field(default=Decimal("0.2"), ge=0, le=1, allow_inf_nan=False)
    source: AverageSource = AverageSource.TYPED
    samples: int = Field(default=0, ge=0)


class OutcomeMix(BaseModel):
    """Share of messages by outcome. Pleasantries and blocked messages make no
    model call; answered and refused messages make the answer call."""

    model_config = ConfigDict(frozen=True)

    answered: Decimal = Share
    refused: Decimal = Share
    pleasantry: Decimal = Share
    blocked: Decimal = Share

    @model_validator(mode="after")
    def _sums_to_one(self) -> OutcomeMix:
        total = self.answered + self.refused + self.pleasantry + self.blocked
        if abs(total - 1) > Decimal("0.001"):
            raise ValueError("outcome shares must add up to 1 (100%)")
        return self


class TrafficProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    conversations_per_day: Decimal = Field(ge=0, le=10**12, allow_inf_nan=False)
    messages_per_conversation: Decimal = Field(ge=0, le=10**6, allow_inf_nan=False)
    mix: OutcomeMix


class PricedModel(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_kind: ProviderKind
    model_name: str = Field(min_length=1, max_length=200)


class ModelSetup(BaseModel):
    """One candidate pair of models to price. A stage left as None is not used."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1, max_length=100)
    answer: PricedModel | None
    judge: PricedModel | None


class StageCost(BaseModel):
    """One stage of a setup. `share` is its part of the cost per message (0-1)."""

    stage: UsageStage
    model: str
    model_name: str
    per_call: Decimal
    per_message: Decimal
    per_day: Decimal
    share: Decimal = Decimal(0)


class CostEstimate(BaseModel):
    setup: str
    per_message: Decimal
    per_conversation: Decimal
    per_day: Decimal
    per_month: Decimal
    stages: list[StageCost]
    conversations_per_day_under_cap: Decimal | None
    missing_prices: list[str] = Field(default_factory=list)
    averages_source: AverageSource

    @property
    def complete(self) -> bool:
        return not self.missing_prices


class CostCalculator:
    """Estimates cost per message, conversation, day and month for model setups.

    Answered and refused messages make the answer call; the judge runs only
    on answered ones, `judge_rate` of the time. Pleasantries and blocked
    messages never reach a model. Token averages come from real traffic when
    there is enough of it, else from playground and test-set runs, else from
    typed-in values. Models with no price count as free and are listed in
    `missing_prices`. Results are rounded to 6 decimal places, like the
    `numeric(12,6)` columns. This is the only cost estimator: the dashboard's
    calculator route uses it too.
    """

    PLACES: ClassVar[Decimal] = Decimal("0.000001")
    PRECISION: ClassVar[int] = 60

    def __init__(self, prices: PriceBook, days_per_month: int = 30, min_samples: int = 20) -> None:
        if days_per_month < 1 or min_samples < 1:
            raise ValueError("days_per_month and min_samples must be at least 1")
        self._prices = prices
        self._days_per_month = Decimal(days_per_month)
        self._min_samples = min_samples

    def choose_averages(
        self,
        traffic: StageAverages | None,
        test_runs: StageAverages | None,
        typed: StageAverages,
    ) -> StageAverages:
        """Real traffic first, then test runs, if each has enough samples."""
        for candidate in (traffic, test_runs):
            if candidate is not None and candidate.samples >= self._min_samples:
                return candidate
        return typed

    @staticmethod
    def averages_from_usage(
        records: Sequence[StageUsageRecord], answered_messages: int, source: AverageSource
    ) -> StageAverages:
        """Per-request averages from stored usage rows. Rows without a model
        request (guard paths, embeddings) are ignored."""
        answer = [r for r in records if r.stage == UsageStage.ANSWER and r.model_requests > 0]
        judge = [r for r in records if r.stage == UsageStage.JUDGE and r.model_requests > 0]
        rate = Decimal(len(judge)) / Decimal(answered_messages) if answered_messages > 0 else 0
        return StageAverages(
            answer=CostCalculator._mean(answer),
            judge=CostCalculator._mean(judge),
            judge_rate=min(Decimal(rate), Decimal(1)),
            source=source,
            samples=len(answer),
        )

    def estimate(
        self,
        profile: TrafficProfile,
        setup: ModelSetup,
        averages: StageAverages,
        daily_cap_usd: Decimal | None = None,
    ) -> CostEstimate:
        with localcontext() as ctx:
            ctx.prec = self.PRECISION
            return self._estimate(profile, setup, averages, daily_cap_usd)

    def _estimate(
        self,
        profile: TrafficProfile,
        setup: ModelSetup,
        averages: StageAverages,
        daily_cap_usd: Decimal | None,
    ) -> CostEstimate:
        if daily_cap_usd is not None and (not daily_cap_usd.is_finite() or daily_cap_usd < 0):
            raise ValueError("the daily cap must be a non-negative number")
        missing: list[str] = []
        mix = profile.mix
        # How often each stage runs per visitor message.
        runs = {
            UsageStage.ANSWER: (setup.answer, averages.answer, mix.answered + mix.refused),
            UsageStage.JUDGE: (setup.judge, averages.judge, mix.answered * averages.judge_rate),
        }
        messages_per_day = profile.conversations_per_day * profile.messages_per_conversation
        parts: list[tuple[UsageStage, PricedModel, Decimal, Decimal]] = []
        for stage, (model, avg, rate) in runs.items():
            if model is not None:
                call = self._call_cost(model, avg, missing)
                parts.append((stage, model, call, rate * call))
        per_message = sum((p[3] for p in parts), Decimal(0))
        per_conversation = per_message * profile.messages_per_conversation
        per_day = per_message * messages_per_day

        under_cap: Decimal | None = None
        if daily_cap_usd is not None and per_conversation > 0:
            under_cap = (daily_cap_usd / per_conversation).to_integral_value(rounding=ROUND_FLOOR)

        stages = [
            StageCost(
                stage=stage,
                model=self._label(model),
                model_name=model.model_name,
                per_call=self._round(call),
                per_message=self._round(stage_per_message),
                per_day=self._round(stage_per_message * messages_per_day),
                share=(stage_per_message / per_message).quantize(Decimal("0.0001"))
                if per_message > 0
                else Decimal(0),
            )
            for stage, model, call, stage_per_message in parts
        ]
        return CostEstimate(
            setup=setup.name,
            per_message=self._round(per_message),
            per_conversation=self._round(per_conversation),
            per_day=self._round(per_day),
            per_month=self._round(per_day * self._days_per_month),
            stages=stages,
            conversations_per_day_under_cap=under_cap,
            missing_prices=list(dict.fromkeys(missing)),
            averages_source=averages.source,
        )

    def compare(
        self,
        profile: TrafficProfile,
        setups: Sequence[ModelSetup],
        averages: StageAverages,
        daily_cap_usd: Decimal | None = None,
    ) -> list[CostEstimate]:
        """Estimates for several setups, cheapest per day first."""
        estimates = [self.estimate(profile, s, averages, daily_cap_usd) for s in setups]
        return sorted(estimates, key=lambda e: (e.per_day, e.setup))

    def _call_cost(self, model: PricedModel, avg: CallAverages, missing: list[str]) -> Decimal:
        price = self._prices.price(model.provider_kind, model.model_name)
        if price is None:
            missing.append(self._label(model))
            return Decimal(0)
        per_request = price.rate(
            avg.input_tokens, avg.output_tokens, avg.cache_read_tokens, avg.cache_write_tokens
        )
        return per_request * avg.model_requests

    @staticmethod
    def _mean(rows: Sequence[StageUsageRecord]) -> CallAverages:
        if not rows:
            return CallAverages(input_tokens=Decimal(0), output_tokens=Decimal(0))
        requests = Decimal(sum(row.model_requests for row in rows))
        count = requests or Decimal(len(rows))
        totals = TokenCounts()
        for row in rows:
            totals = totals + TokenCounts(
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cache_read_tokens=row.cache_read_tokens,
                cache_write_tokens=row.cache_write_tokens,
            )
        return CallAverages(
            input_tokens=Decimal(totals.input_tokens) / count,
            output_tokens=Decimal(totals.output_tokens) / count,
            cache_read_tokens=Decimal(totals.cache_read_tokens) / count,
            cache_write_tokens=Decimal(totals.cache_write_tokens) / count,
            model_requests=min(requests / Decimal(len(rows)), Decimal(100)),
        )

    @classmethod
    def _round(cls, value: Decimal) -> Decimal:
        return value.quantize(cls.PLACES, rounding=ROUND_HALF_UP)

    @staticmethod
    def _label(model: PricedModel) -> str:
        return f"{model.provider_kind}:{model.model_name}"
