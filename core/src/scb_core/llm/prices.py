"""Model prices: defaults from genai-prices, overridden by the dashboard table."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import ClassVar

from genai_prices.data_snapshot import get_snapshot
from genai_prices.types import TieredPrices
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.db.enums import PriceSource, ProviderKind
from scb_core.db.models import ModelPrice

MILLION = Decimal(1_000_000)


class TokenCounts(BaseModel):
    """Token counts for pricing. `input_tokens` includes cached tokens."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)

    def __add__(self, other: TokenCounts) -> TokenCounts:
        return TokenCounts(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
        )


class TokenPrice(BaseModel):
    """USD per million tokens. Missing cache prices fall back to the input price."""

    model_config = ConfigDict(frozen=True)

    input_per_mtok: Decimal = Field(ge=0, allow_inf_nan=False)
    output_per_mtok: Decimal = Field(ge=0, allow_inf_nan=False)
    cache_read_per_mtok: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    cache_write_per_mtok: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    source: PriceSource = PriceSource.MANUAL

    def cost(self, tokens: TokenCounts) -> Decimal:
        """Cost in USD of the given tokens at this price."""
        return self.rate(
            Decimal(tokens.input_tokens),
            Decimal(tokens.output_tokens),
            Decimal(tokens.cache_read_tokens),
            Decimal(tokens.cache_write_tokens),
        )

    def rate(
        self,
        input_tokens: Decimal,
        output_tokens: Decimal,
        cache_read_tokens: Decimal = Decimal(0),
        cache_write_tokens: Decimal = Decimal(0),
    ) -> Decimal:
        """Cost in USD for (possibly fractional, averaged) token counts.

        `input_tokens` includes the cached ones; those are charged at the
        cache prices instead of the input price.
        """
        uncached = max(input_tokens - cache_read_tokens - cache_write_tokens, Decimal(0))
        read = self.input_per_mtok if self.cache_read_per_mtok is None else self.cache_read_per_mtok
        write = (
            self.input_per_mtok if self.cache_write_per_mtok is None else self.cache_write_per_mtok
        )
        total = (
            uncached * self.input_per_mtok
            + cache_read_tokens * read
            + cache_write_tokens * write
            + output_tokens * self.output_per_mtok
        )
        return total / MILLION


class ModelPriceEntry(BaseModel):
    """One row of the `model_prices` table."""

    model_config = ConfigDict(frozen=True)

    provider_kind: ProviderKind
    model_name: str
    price: TokenPrice


class PriceBook:
    """Answers "what does this model cost?".

    Manual entries (the dashboard's price table) always win. Otherwise the
    price comes from genai-prices, the same data Pydantic AI uses for
    `RunUsage.cost`. Local and custom endpoints have no default price.
    """

    # genai-prices provider ids for each kind; None means no public price list.
    _CATALOG_IDS: ClassVar[dict[ProviderKind, str | None]] = {
        ProviderKind.OPENAI: "openai",
        ProviderKind.ANTHROPIC: "anthropic",
        ProviderKind.GOOGLE: "google",
        ProviderKind.GROQ: "groq",
        ProviderKind.MISTRAL: "mistral",
        ProviderKind.OPENROUTER: "openrouter",
        ProviderKind.BEDROCK: "aws",
        ProviderKind.OLLAMA: None,
        ProviderKind.OPENAI_COMPATIBLE: None,
    }

    def __init__(self, entries: Iterable[ModelPriceEntry] = (), use_defaults: bool = True) -> None:
        self._manual = {(e.provider_kind, e.model_name): e.price for e in entries}
        self._use_defaults = use_defaults

    def price(self, kind: ProviderKind | str, model_name: str) -> TokenPrice | None:
        """The price to use for a model, or None when nobody knows it."""
        try:
            provider_kind = ProviderKind(kind)
        except ValueError:
            return None
        manual = self._manual.get((provider_kind, model_name))
        if manual is not None:
            return manual
        return self.default_price(provider_kind, model_name) if self._use_defaults else None

    def cost(
        self, kind: ProviderKind | str, model_name: str, tokens: TokenCounts
    ) -> Decimal | None:
        price = self.price(kind, model_name)
        return None if price is None else price.cost(tokens)

    def default_price(self, kind: ProviderKind, model_name: str) -> TokenPrice | None:
        """The genai-prices price for a model, used to pre-fill the price table."""
        catalog_id = self._CATALOG_IDS.get(kind)
        if catalog_id is None or not model_name:
            return None
        try:
            _, info = get_snapshot().find_provider_model(model_name, None, catalog_id, None)
            prices = info.get_prices(datetime.now(tz=UTC))
        except (LookupError, ValueError):
            return None
        values = {
            name: self._flat(getattr(prices, name, None))
            for name in ("input_mtok", "output_mtok", "cache_read_mtok", "cache_write_mtok")
        }
        if values["input_mtok"] is None or values["output_mtok"] is None:
            return None
        return TokenPrice(
            input_per_mtok=values["input_mtok"],
            output_per_mtok=values["output_mtok"],
            cache_read_per_mtok=values["cache_read_mtok"],
            cache_write_per_mtok=values["cache_write_mtok"],
            source=PriceSource.DEFAULT,
        )

    def catalog(self) -> list[ModelPriceEntry]:
        """Every model genai-prices can price, for each provider kind we support.

        The dashboard's "import defaults" fills the price table from this.
        """
        providers = {p.id: p for p in get_snapshot().providers}
        entries: dict[tuple[ProviderKind, str], ModelPriceEntry] = {}
        for kind, catalog_id in self._CATALOG_IDS.items():
            provider = providers.get(catalog_id) if catalog_id else None
            for model in provider.models if provider else []:
                price = self.default_price(kind, model.id)
                if price is not None and (kind, model.id) not in entries:
                    entries[(kind, model.id)] = ModelPriceEntry(
                        provider_kind=kind, model_name=model.id, price=price
                    )
        return list(entries.values())

    @staticmethod
    def _flat(value: object) -> Decimal | None:
        """Our calls are small, so tiered prices use their base tier."""
        if isinstance(value, TieredPrices):
            return value.base
        if isinstance(value, Decimal):
            return value
        return None


class PriceTable:
    """Loads the dashboard's `model_prices` table into a PriceBook.

    Table rows win over genai-prices. A cache price of 0 in the table means
    "not set" (the column defaults to 0), so cached tokens are then charged
    at the input price rather than for free.
    """

    def __init__(
        self,
        database: Database,
        clock: Clock | None = None,
        ttl: timedelta = timedelta(seconds=60),
    ) -> None:
        self._database = database
        self._clock = clock or Clock()
        self._ttl = ttl
        self._cached: tuple[datetime, PriceBook] | None = None

    async def book(self) -> PriceBook:
        """The current book, reloaded at most once per `ttl` so dashboard
        edits reach the running pipeline without a restart."""
        now = self._clock.now()
        if self._cached is None or now - self._cached[0] >= self._ttl:
            self._cached = (now, await self.load())
        return self._cached[1]

    async def load(self, use_defaults: bool = True) -> PriceBook:
        async with self._database.session() as session:
            rows = (await session.scalars(select(ModelPrice))).all()
        entries = [
            ModelPriceEntry(
                provider_kind=ProviderKind(row.provider_kind),
                model_name=row.model_name,
                price=TokenPrice(
                    input_per_mtok=row.input_per_mtok,
                    output_per_mtok=row.output_per_mtok,
                    cache_read_per_mtok=row.cache_read_per_mtok or None,
                    cache_write_per_mtok=row.cache_write_per_mtok or None,
                    source=PriceSource(row.source),
                ),
            )
            for row in rows
        ]
        return PriceBook(entries, use_defaults=use_defaults)
