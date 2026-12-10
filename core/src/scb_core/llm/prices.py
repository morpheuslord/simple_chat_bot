"""Model prices: the genai-prices catalog, overridden by the dashboard table."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from importlib.metadata import version as package_version
from typing import Any, ClassVar, Protocol

from genai_prices.data_snapshot import DataSnapshot, get_snapshot
from genai_prices.types import Provider, TieredPrices, _providers_from_raw
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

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


class CatalogRejected(ValueError):
    """A price list that failed a check. The message is short and safe to show admins."""


class PriceCatalog:
    """One genai-prices data set: the copy bundled with the package, or a newer
    download that `PriceCatalogUpdater` checked and stored.

    Lookups use genai-prices' own model matching, so dated or prefixed model
    names find their price the same way Pydantic AI's `RunUsage.cost` does.
    """

    # genai-prices provider ids for each kind; None means no public price list.
    PROVIDER_IDS: ClassVar[dict[ProviderKind, str | None]] = {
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
    _bundled: ClassVar[PriceCatalog | None] = None

    def __init__(
        self,
        snapshot: DataSnapshot,
        *,
        fetched_at: datetime | None = None,
        digest: str | None = None,
    ) -> None:
        self._snapshot = snapshot
        self.fetched_at = fetched_at  # None for the bundled copy
        self.digest = digest
        self._entries: list[ModelPriceEntry] | None = None

    @classmethod
    def bundled(cls) -> PriceCatalog:
        """The data that shipped with the installed genai-prices package."""
        if cls._bundled is None:
            cls._bundled = cls(get_snapshot())
        return cls._bundled

    @staticmethod
    def bundled_version() -> str:
        return package_version("genai-prices")

    @classmethod
    def from_providers(
        cls, raw: object, *, fetched_at: datetime | None = None, digest: str | None = None
    ) -> PriceCatalog:
        """Builds a catalog from raw provider data, checked by genai-prices' own models."""
        if not isinstance(raw, list) or not raw:
            raise CatalogRejected("The price list is empty or not a list of providers.")
        try:
            providers = _providers_from_raw(raw)
        except Exception as exc:  # untrusted data: any parse failure means "reject"
            raise CatalogRejected(
                f"The price list does not match the genai-prices format ({type(exc).__name__})."
            ) from None
        snapshot = DataSnapshot(providers, from_auto_update=True)
        return cls(snapshot, fetched_at=fetched_at, digest=digest)

    @property
    def providers(self) -> list[Provider]:
        return self._snapshot.providers

    @property
    def is_bundled(self) -> bool:
        return self.fetched_at is None

    def price(self, kind: ProviderKind, model_name: str) -> TokenPrice | None:
        """The catalog price for a model, or None when the catalog does not know it."""
        catalog_id = self.PROVIDER_IDS.get(kind)
        if catalog_id is None or not model_name:
            return None
        try:
            _, info = self._snapshot.find_provider_model(model_name, None, catalog_id, None)
            prices = info.get_prices(datetime.now(tz=UTC))
            values = {
                name: self._flat(getattr(prices, name, None))
                for name in ("input_mtok", "output_mtok", "cache_read_mtok", "cache_write_mtok")
            }
            if values["input_mtok"] is None or values["output_mtok"] is None:
                return None
            # TokenPrice refuses negative or non-finite values, so a bad entry is "unknown".
            return TokenPrice(
                input_per_mtok=values["input_mtok"],
                output_per_mtok=values["output_mtok"],
                cache_read_per_mtok=values["cache_read_mtok"],
                cache_write_per_mtok=values["cache_write_mtok"],
                source=PriceSource.DEFAULT,
            )
        except (LookupError, ValueError):
            return None

    def entries(self) -> list[ModelPriceEntry]:
        """Every model this catalog can price, for each provider kind we support."""
        if self._entries is None:
            providers = {p.id: p for p in self.providers}
            found: dict[tuple[ProviderKind, str], ModelPriceEntry] = {}
            for kind, catalog_id in self.PROVIDER_IDS.items():
                provider = providers.get(catalog_id) if catalog_id else None
                for model in provider.models if provider else []:
                    price = self.price(kind, model.id)
                    if price is not None and (kind, model.id) not in found:
                        found[(kind, model.id)] = ModelPriceEntry(
                            provider_kind=kind, model_name=model.id, price=price
                        )
            self._entries = list(found.values())
        return self._entries

    @staticmethod
    def _flat(value: object) -> Decimal | None:
        """Our calls are small, so tiered prices use their base tier."""
        if isinstance(value, TieredPrices):
            return value.base
        if isinstance(value, Decimal):
            return value
        return None


class PriceBook:
    """Answers "what does this model cost?".

    A manual row from the dashboard's price table always wins. Next comes the
    price catalog (genai-prices, the data Pydantic AI uses for `RunUsage.cost`,
    kept current by the worker). Last is a stored `default` row, for a model
    the catalog no longer lists. Local and custom endpoints are not in the
    catalog, so they only have prices someone typed in.
    """

    def __init__(
        self,
        entries: Iterable[ModelPriceEntry] = (),
        use_defaults: bool = True,
        catalog: PriceCatalog | None = None,
    ) -> None:
        self._manual: dict[tuple[ProviderKind, str], TokenPrice] = {}
        self._stored: dict[tuple[ProviderKind, str], TokenPrice] = {}
        for e in entries:
            rows = self._manual if e.price.source is PriceSource.MANUAL else self._stored
            rows[(e.provider_kind, e.model_name)] = e.price
        self._use_defaults = use_defaults
        self.price_catalog = catalog or PriceCatalog.bundled()

    def price(self, kind: ProviderKind | str, model_name: str) -> TokenPrice | None:
        """The price to use for a model, or None when nobody knows it."""
        try:
            provider_kind = ProviderKind(kind)
        except ValueError:
            return None
        key = (provider_kind, model_name)
        manual = self._manual.get(key)
        if manual is not None:
            return manual
        if self._use_defaults:
            auto = self.default_price(provider_kind, model_name)
            if auto is not None:
                return auto
        return self._stored.get(key)

    def cost(
        self, kind: ProviderKind | str, model_name: str, tokens: TokenCounts
    ) -> Decimal | None:
        price = self.price(kind, model_name)
        return None if price is None else price.cost(tokens)

    def default_price(self, kind: ProviderKind, model_name: str) -> TokenPrice | None:
        """The catalog price for a model, ignoring the dashboard table."""
        return self.price_catalog.price(kind, model_name)

    def catalog(self) -> list[ModelPriceEntry]:
        """Every model the catalog can price; "import" fills the price table from this."""
        return self.price_catalog.entries()


class CatalogSource(Protocol):
    """Hands out the newest good price catalog (`PriceCatalogStore`)."""

    async def current(self) -> PriceCatalog: ...


class CatalogImport(BaseModel):
    """What copying catalog prices into the table did."""

    added: int = 0
    updated: int = 0
    kept_manual: int = 0


class PriceTable:
    """The dashboard's `model_prices` table, loaded into a PriceBook.

    Manual rows win over the catalog. A cache price of 0 in the table means
    "not set" (the column defaults to 0), so cached tokens are then charged
    at the input price rather than for free.
    """

    PLACES: ClassVar[Decimal] = Decimal("0.000001")  # numeric(12,6)

    def __init__(
        self,
        database: Database,
        clock: Clock | None = None,
        ttl: timedelta = timedelta(seconds=60),
        catalogs: CatalogSource | None = None,
    ) -> None:
        self._database = database
        self._clock = clock or Clock()
        self._ttl = ttl
        self._catalogs = catalogs
        self._cached: tuple[datetime, PriceBook] | None = None

    async def book(self) -> PriceBook:
        """The current book, reloaded at most once per `ttl` so dashboard
        edits and catalog updates reach the running pipeline without a restart."""
        now = self._clock.now()
        if self._cached is None or now - self._cached[0] >= self._ttl:
            self._cached = (now, await self.load())
        return self._cached[1]

    def invalidate(self) -> None:
        """Forget the cached book, so the next `book()` reads fresh rows."""
        self._cached = None

    async def catalog(self) -> PriceCatalog:
        return await self._catalogs.current() if self._catalogs else PriceCatalog.bundled()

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
        return PriceBook(entries, use_defaults=use_defaults, catalog=await self.catalog())

    @classmethod
    def row_values(cls, entry: ModelPriceEntry) -> dict[str, Any]:
        """A price as table columns; an unknown cache price is stored as 0 (unset)."""
        price = entry.price

        def money(value: Decimal | None) -> Decimal:
            return (value or Decimal(0)).quantize(cls.PLACES, rounding=ROUND_HALF_UP)

        return {
            "provider_kind": entry.provider_kind,
            "model_name": entry.model_name[:200],
            "input_per_mtok": money(price.input_per_mtok),
            "output_per_mtok": money(price.output_per_mtok),
            "cache_read_per_mtok": money(price.cache_read_per_mtok),
            "cache_write_per_mtok": money(price.cache_write_per_mtok),
            "source": price.source,
        }

    @classmethod
    async def upsert(cls, session: AsyncSession, entry: ModelPriceEntry) -> ModelPrice | None:
        """Insert or replace one row. A catalog price never replaces a manual one,
        so None comes back when a manual row was in the way."""
        values = cls.row_values(entry)
        keep_manual = (
            ModelPrice.source == PriceSource.DEFAULT
            if entry.price.source is PriceSource.DEFAULT
            else None
        )
        stmt = (
            insert(ModelPrice)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["provider_kind", "model_name"], set_=values, where=keep_manual
            )
            .returning(ModelPrice)
        )
        row: ModelPrice | None = (await session.execute(stmt)).scalar_one_or_none()
        return row

    async def import_catalog(
        self, catalog: PriceCatalog, *, existing_only: bool = False
    ) -> CatalogImport:
        """Copy catalog prices into the table without touching manual rows.

        With `existing_only` only `default` rows already in the table are
        refreshed (what the scheduled update does); otherwise every catalog
        model is added too (the dashboard's "import" button).
        """
        result = CatalogImport()
        async with self._database.session() as session:
            rows = await session.scalars(select(ModelPrice))
            existing = {(r.provider_kind, r.model_name): r for r in rows}
            for entry in catalog.entries():
                row = existing.get((entry.provider_kind, entry.model_name[:200]))
                if row is not None and row.source is PriceSource.MANUAL:
                    result.kept_manual += 1
                elif row is not None:
                    if self._differs(row, entry):
                        still_default = ModelPrice.source == PriceSource.DEFAULT
                        await session.execute(
                            update(ModelPrice)
                            .where(ModelPrice.id == row.id, still_default)
                            .values(**self.row_values(entry))
                        )
                    result.updated += 1
                elif not existing_only and await self.upsert(session, entry) is not None:
                    result.added += 1
            await session.commit()
        self.invalidate()
        return result

    @classmethod
    def _differs(cls, row: ModelPrice, entry: ModelPriceEntry) -> bool:
        values = cls.row_values(entry)
        return any(
            getattr(row, column) != values[column]
            for column in (
                "input_per_mtok",
                "output_per_mtok",
                "cache_read_per_mtok",
                "cache_write_per_mtok",
            )
        )
