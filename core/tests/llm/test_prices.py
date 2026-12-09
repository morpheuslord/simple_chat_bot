"""PriceBook and TokenPrice: defaults, overrides, cache pricing, bad input."""

from __future__ import annotations

from decimal import Decimal

import pytest
from scb_core.db.enums import PriceSource, ProviderKind
from scb_core.llm.prices import (
    ModelPriceEntry,
    PriceBook,
    TokenCounts,
    TokenPrice,
)


def _price(**kw: str) -> TokenPrice:
    return TokenPrice(**{k: Decimal(v) for k, v in kw.items()})


def test_cost_splits_uncached_and_cached_input() -> None:
    price = _price(
        input_per_mtok="1",
        output_per_mtok="5",
        cache_read_per_mtok="0.1",
        cache_write_per_mtok="1.25",
    )
    tokens = TokenCounts(
        input_tokens=1_000_000,
        output_tokens=200_000,
        cache_read_tokens=400_000,
        cache_write_tokens=100_000,
    )
    # 500k uncached * 1 + 400k * 0.1 + 100k * 1.25 + 200k * 5, all per million
    assert price.cost(tokens) == Decimal("0.5") + Decimal("0.04") + Decimal("0.125") + Decimal("1")


def test_missing_cache_prices_fall_back_to_input_price() -> None:
    price = _price(input_per_mtok="2", output_per_mtok="0")
    tokens = TokenCounts(input_tokens=10, cache_read_tokens=4, cache_write_tokens=6)
    assert price.cost(tokens) == Decimal(20) / Decimal(1_000_000)


def test_zero_cache_price_is_respected_not_replaced() -> None:
    price = _price(input_per_mtok="2", output_per_mtok="0", cache_read_per_mtok="0")
    tokens = TokenCounts(input_tokens=10, cache_read_tokens=10)
    assert price.cost(tokens) == 0


def test_cached_tokens_larger_than_input_never_go_negative() -> None:
    price = _price(input_per_mtok="1", output_per_mtok="1")
    tokens = TokenCounts(input_tokens=5, cache_read_tokens=10)
    assert price.cost(tokens) >= 0


def test_decimal_precision_is_kept_for_tiny_costs() -> None:
    price = _price(input_per_mtok="0.075", output_per_mtok="0.3")
    cost = price.cost(TokenCounts(input_tokens=1, output_tokens=1))
    assert cost == Decimal("0.000000375")


def test_huge_token_counts_do_not_overflow() -> None:
    price = _price(input_per_mtok="15", output_per_mtok="75")
    cost = price.cost(TokenCounts(input_tokens=10**15, output_tokens=10**15))
    assert cost == Decimal(90) * Decimal(10**9)


@pytest.mark.parametrize("bad", ["-1", "NaN", "Infinity"])
def test_prices_reject_negative_and_non_finite(bad: str) -> None:
    with pytest.raises(ValueError):
        TokenPrice(input_per_mtok=Decimal(bad), output_per_mtok=Decimal(1))


def test_negative_token_counts_are_rejected() -> None:
    with pytest.raises(ValueError):
        TokenCounts(input_tokens=-1)


def test_defaults_come_from_genai_prices() -> None:
    book = PriceBook()
    price = book.price(ProviderKind.ANTHROPIC, "claude-haiku-4-5")
    assert price is not None
    assert price.source is PriceSource.DEFAULT
    assert price.input_per_mtok > 0
    assert price.output_per_mtok > price.input_per_mtok


def test_manual_override_wins_over_default() -> None:
    manual = _price(input_per_mtok="9", output_per_mtok="9")
    book = PriceBook(
        [
            ModelPriceEntry(
                provider_kind=ProviderKind.ANTHROPIC, model_name="claude-haiku-4-5", price=manual
            )
        ]
    )
    assert book.price("anthropic", "claude-haiku-4-5") == manual


def test_defaults_can_be_switched_off() -> None:
    assert PriceBook(use_defaults=False).price(ProviderKind.OPENAI, "gpt-4.1-mini") is None


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        (ProviderKind.OLLAMA, "llama3.2"),
        (ProviderKind.OPENAI_COMPATIBLE, "gpt-4.1-mini"),
        (ProviderKind.OPENAI, "no-such-model-zzz"),
        (ProviderKind.OPENAI, ""),
        ("not-a-kind", "gpt-4.1-mini"),
    ],
)
def test_unknown_prices_are_none(kind: ProviderKind | str, name: str) -> None:
    book = PriceBook()
    assert book.price(kind, name) is None
    assert book.cost(kind, name, TokenCounts(input_tokens=10)) is None


def test_cost_uses_the_book_price() -> None:
    manual = _price(input_per_mtok="1", output_per_mtok="2")
    book = PriceBook(
        [ModelPriceEntry(provider_kind=ProviderKind.OLLAMA, model_name="m", price=manual)]
    )
    assert book.cost(ProviderKind.OLLAMA, "m", TokenCounts(input_tokens=1_000_000)) == 1


def test_catalog_lists_priced_models_for_every_public_provider_kind() -> None:
    entries = PriceBook().catalog()
    kinds = {e.provider_kind for e in entries}
    assert {ProviderKind.OPENAI, ProviderKind.ANTHROPIC, ProviderKind.GOOGLE} <= kinds
    assert ProviderKind.OLLAMA not in kinds and ProviderKind.OPENAI_COMPATIBLE not in kinds
    keys = [(e.provider_kind, e.model_name) for e in entries]
    assert len(keys) == len(set(keys))
    assert all(
        e.price.source is PriceSource.DEFAULT and e.price.input_per_mtok >= 0 for e in entries
    )
