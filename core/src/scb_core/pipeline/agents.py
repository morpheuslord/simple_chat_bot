"""The shared "exactly one model call" runner used by the answer and judge agents."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, UsageLimits, capture_run_messages
from pydantic_ai.exceptions import (
    FallbackExceptionGroup,
    ModelAPIError,
    ModelRequestTimeout,
    ModelTimeoutError,
    RunTimedOut,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelMessage

from scb_core.db.enums import UsageStage
from scb_core.llm.factory import BuiltModel, ModelCallLimits
from scb_core.llm.usage import StageUsageRecord, UsageRecorder

logger = logging.getLogger(__name__)


class CallFailure(StrEnum):
    INVALID_OUTPUT = "invalid_output"
    LIMIT_EXCEEDED = "limit_exceeded"
    PROVIDER_ERROR = "provider_error"
    TIMEOUT = "timeout"


class CallBudget(BaseModel):
    """Limits for one agent run on top of the model's own output cap."""

    model_config = ConfigDict(frozen=True)

    output_retries: int = Field(default=0, ge=0, le=1)
    input_tokens_limit: int | None = Field(default=16_000, ge=1)
    cost_limit_usd: Decimal | None = Field(default=Decimal("0.05"), ge=0, allow_inf_nan=False)


@dataclass
class CallResult[OutT]:
    output: OutT | None
    failure: CallFailure | None
    usage: StageUsageRecord
    messages: list[ModelMessage] = field(default_factory=list)


class SingleCallAgent[DepsT, OutT]:
    """Runs a Pydantic AI agent for one model request and never raises.

    `request_limit` is 1 plus the allowed output retries (0 by default), so a
    bad answer costs at most that many calls. Every failure is turned into a
    `CallFailure`, and usage is recorded from the captured messages either way.
    """

    def __init__(
        self, agent: Agent[DepsT, OutT], recorder: UsageRecorder, stage: UsageStage
    ) -> None:
        self._agent = agent
        self._recorder = recorder
        self._stage = stage

    @property
    def agent(self) -> Agent[DepsT, OutT]:
        return self._agent

    async def _call(
        self,
        built: BuiltModel,
        prompt: str,
        deps: DepsT,
        limits: ModelCallLimits,
        budget: CallBudget,
        is_test: bool,
    ) -> CallResult[OutT]:
        attempts = 1 + budget.output_retries
        usage_limits = UsageLimits(
            request_limit=attempts,
            input_tokens_limit=budget.input_tokens_limit,
            output_tokens_limit=limits.max_output_tokens * attempts,
            # Only set when Pydantic AI can price the model, else it can't be enforced.
            cost_limit=budget.cost_limit_usd if built.cost_limit_enforceable else None,
        )
        output: OutT | None = None
        failure: CallFailure | None = None
        started = time.perf_counter()
        with capture_run_messages() as messages:
            try:
                result = await self._agent.run(
                    prompt,
                    model=built.model,
                    deps=deps,
                    usage_limits=usage_limits,
                    retries={"output": budget.output_retries, "tools": 0},
                    timeout=limits.timeout_s * attempts,
                )
                output = result.output
            except Exception as exc:  # every failure becomes a canned reply upstream
                failure = self.classify(exc)
                logger.warning("%s call failed: %s", self._stage, type(exc).__name__)
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage = self._recorder.from_messages(self._stage, built, messages, latency_ms, is_test)
        return CallResult(output=output, failure=failure, usage=usage, messages=list(messages))

    @staticmethod
    def classify(exc: BaseException) -> CallFailure:
        """Map a Pydantic AI (or other) error to what the pipeline does next."""
        if isinstance(exc, UsageLimitExceeded):
            return CallFailure.LIMIT_EXCEEDED
        if isinstance(exc, RunTimedOut | ModelRequestTimeout | ModelTimeoutError | TimeoutError):
            return CallFailure.TIMEOUT
        if isinstance(exc, ModelAPIError | FallbackExceptionGroup):
            return CallFailure.PROVIDER_ERROR
        if isinstance(exc, UnexpectedModelBehavior):
            return CallFailure.INVALID_OUTPUT
        return CallFailure.PROVIDER_ERROR
