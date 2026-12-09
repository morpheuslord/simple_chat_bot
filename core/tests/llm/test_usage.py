"""UsageRecorder: rows from captured messages, pricing per producing model."""

from __future__ import annotations

from decimal import Decimal

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RequestUsage
from scb_core.db.enums import ProviderKind, UsageStage
from scb_core.llm.factory import BuiltModel, ModelChoice
from scb_core.llm.prices import ModelPriceEntry, PriceBook, TokenPrice
from scb_core.llm.usage import UsageRecorder

MAIN = ModelChoice(ProviderKind.OLLAMA, "main-model", True)
BACKUP = ModelChoice(ProviderKind.OPENAI_COMPATIBLE, "backup-model", True)


def _book() -> PriceBook:
    return PriceBook(
        [
            ModelPriceEntry(
                provider_kind=ProviderKind.OLLAMA,
                model_name="main-model",
                price=TokenPrice(input_per_mtok=Decimal(1), output_per_mtok=Decimal(2)),
            ),
            ModelPriceEntry(
                provider_kind=ProviderKind.OPENAI_COMPATIBLE,
                model_name="backup-model",
                price=TokenPrice(input_per_mtok=Decimal(10), output_per_mtok=Decimal(20)),
            ),
        ],
        use_defaults=False,
    )


def _built() -> BuiltModel:
    return BuiltModel(model=TestModel(), choices=(MAIN, BACKUP))


def _response(name: str | None, inp: int, out: int, cost: Decimal | None = None) -> ModelResponse:
    return ModelResponse(
        parts=[TextPart("x")],
        model_name=name,
        usage=RequestUsage(input_tokens=inp, output_tokens=out, cost=cost),
    )


def test_row_sums_tokens_and_counts_requests() -> None:
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart("q")]),
        _response("main-model", 1_000_000, 500_000),
    ]
    row = UsageRecorder(_book()).from_messages(UsageStage.ANSWER, _built(), messages, 42, False)
    assert row.model_requests == 1
    assert row.input_tokens == 1_000_000
    assert row.output_tokens == 500_000
    assert row.cost_usd == Decimal(2)
    assert row.cost_known
    assert (row.provider_kind, row.model_name) == ("ollama", "main-model")
    assert row.latency_ms == 42
    assert not row.is_test


def test_fallback_response_is_priced_as_the_fallback_model() -> None:
    messages = [_response("backup-model-2026", 1_000_000, 0)]
    row = UsageRecorder(_book()).from_messages(UsageStage.ANSWER, _built(), messages, 1, True)
    assert row.cost_usd == Decimal(10)
    assert row.model_name == "backup-model"
    assert row.is_test


def test_unknown_price_uses_provider_cost_then_flags_unknown() -> None:
    book = PriceBook(use_defaults=False)
    with_cost = [_response("main-model", 10, 10, cost=Decimal("0.5"))]
    row = UsageRecorder(book).from_messages(UsageStage.JUDGE, _built(), with_cost, 1, False)
    assert row.cost_usd == Decimal("0.5")
    assert row.cost_known
    without = [_response("main-model", 10, 10)]
    row = UsageRecorder(book).from_messages(UsageStage.JUDGE, _built(), without, 1, False)
    assert row.cost_usd == 0
    assert not row.cost_known


def test_no_responses_means_zero_requests() -> None:
    row = UsageRecorder(_book()).from_messages(UsageStage.ANSWER, _built(), [], 5, False)
    assert row.model_requests == 0
    assert row.cost_usd == 0
    assert row.model_name == "main-model"


def test_negative_latency_is_clamped() -> None:
    row = UsageRecorder(_book()).from_messages(UsageStage.ANSWER, _built(), [], -3, False)
    assert row.latency_ms == 0


def test_no_model_and_local_rows_are_free() -> None:
    recorder = UsageRecorder(_book())
    none_row = recorder.no_model(UsageStage.ANSWER, is_test=False)
    assert (none_row.provider_kind, none_row.model_name, none_row.cost_usd) == (
        "none",
        "none",
        Decimal(0),
    )
    local = recorder.local(UsageStage.EMBED_QUERY, "bge-small", 7, is_test=True)
    assert (local.provider_kind, local.cost_usd, local.latency_ms) == ("local", Decimal(0), 7)
    assert local.model_requests == 0
