"""Per-stage usage rows: tokens, requests, cost and latency."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field
from pydantic_ai.messages import ModelMessage, ModelResponse

from scb_core.db import Database
from scb_core.db.enums import UsageStage
from scb_core.db.models import StageUsage
from scb_core.llm.factory import BuiltModel
from scb_core.llm.prices import PriceBook, TokenCounts


class StageUsageRecord(BaseModel):
    """One `stage_usage` row, before it is tied to a request or test result.

    `provider_kind` is a provider kind, `"local"` for the on-box embedding
    model, or `"none"` when the stage ended without any model.
    `cost_known` is False when no price was found, so the zero is a guess.
    """

    stage: UsageStage
    provider_kind: str
    model_name: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    model_requests: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    cost_usd: Decimal = Decimal(0)
    cost_known: bool = True
    latency_ms: int = Field(default=0, ge=0)
    is_test: bool = False


class UsageRecorder:
    """Builds usage rows from Pydantic AI messages, priced by the PriceBook.

    Rows are built from the run's captured messages rather than `RunUsage`,
    so failed runs (limits hit, bad output) are still counted, and each
    response is priced as the model that actually produced it (a fallback
    model may have answered).
    """

    NO_MODEL = "none"
    LOCAL = "local"

    def __init__(self, prices: PriceBook) -> None:
        self._prices = prices

    def update_prices(self, prices: PriceBook) -> None:
        """Swap in a fresher price book (the dashboard's table may change)."""
        self._prices = prices

    def from_messages(
        self,
        stage: UsageStage,
        built: BuiltModel,
        messages: Sequence[ModelMessage],
        latency_ms: int,
        is_test: bool,
    ) -> StageUsageRecord:
        responses = [m for m in messages if isinstance(m, ModelResponse)]
        choice = built.choice_for(responses[-1].model_name if responses else None)
        cost = Decimal(0)
        cost_known = True
        totals = TokenCounts()
        for response in responses:
            usage = response.usage
            tokens = TokenCounts(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
            )
            totals = totals + tokens
            producer = built.choice_for(response.model_name)
            priced = self._prices.cost(producer.provider_kind, producer.model_name, tokens)
            if priced is None:
                priced = usage.cost
            if priced is None:
                cost_known = False
            else:
                cost += priced
        return StageUsageRecord(
            stage=stage,
            provider_kind=str(choice.provider_kind),
            model_name=choice.model_name,
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            cache_read_tokens=totals.cache_read_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            model_requests=len(responses),
            cost_usd=cost,
            cost_known=cost_known,
            latency_ms=max(latency_ms, 0),
            is_test=is_test,
        )

    def no_model(self, stage: UsageStage, is_test: bool) -> StageUsageRecord:
        """A zero-cost row for paths that ended without calling a model."""
        return StageUsageRecord(
            stage=stage, provider_kind=self.NO_MODEL, model_name=self.NO_MODEL, is_test=is_test
        )

    def local(
        self, stage: UsageStage, model_name: str, latency_ms: int, is_test: bool
    ) -> StageUsageRecord:
        """A zero-cost row for on-box models (query embedding)."""
        return StageUsageRecord(
            stage=stage,
            provider_kind=self.LOCAL,
            model_name=model_name,
            latency_ms=max(latency_ms, 0),
            is_test=is_test,
        )


class StageUsageWriter:
    """Stores usage rows in `stage_usage`, tied to a request or a test result."""

    def __init__(self, database: Database) -> None:
        self._database = database

    async def save(
        self,
        bot_id: UUID,
        records: Sequence[StageUsageRecord],
        request_id: int | None = None,
        test_run_result_id: UUID | None = None,
    ) -> None:
        if not records:
            return
        async with self._database.session() as session:
            session.add_all(
                StageUsage(
                    request_id=request_id,
                    test_run_result_id=test_run_result_id,
                    bot_id=bot_id,
                    stage=r.stage,
                    provider_kind=r.provider_kind[:32],
                    model_name=r.model_name[:200],
                    input_tokens=r.input_tokens,
                    output_tokens=r.output_tokens,
                    cache_read_tokens=r.cache_read_tokens,
                    cache_write_tokens=r.cache_write_tokens,
                    model_requests=r.model_requests,
                    tool_calls=r.tool_calls,
                    cost_usd=r.cost_usd,
                    latency_ms=r.latency_ms,
                    is_test=r.is_test,
                )
                for r in records
            )
            await session.commit()
