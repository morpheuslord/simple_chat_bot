"""Keeps the genai-prices catalog current without a package upgrade.

The worker downloads the latest price list once a day, checks it hard (it is
untrusted input), and stores it in the `settings` table. Every process then
prices requests with it through `PriceTable`. A failed or suspicious download
never replaces the last good catalog; the failure is recorded for the
dashboard instead.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar

import httpx
from genai_prices.types import ModelPrice as CatalogModelPrice
from genai_prices.types import TieredPrices
from genai_prices.update_prices import DEFAULT_UPDATE_URL
from pydantic import BaseModel, ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from scb_core.clock import Clock
from scb_core.db import Database
from scb_core.db.models import SettingEntry
from scb_core.llm.prices import CatalogRejected, PriceCatalog, PriceTable

log = logging.getLogger(__name__)


class PriceCatalogStatus(BaseModel):
    """What the dashboard shows about the catalog: where it came from and how the
    last refresh went. `digest` is None while the bundled copy is in use."""

    digest: str | None = None
    fetched_at: datetime | None = None
    models: int | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None


class PriceCatalogStore:
    """The newest good catalog and its status, kept in the `settings` table.

    `current()` re-reads the large payload only when the stored digest
    changes, so asking for it on every `PriceTable` reload stays cheap.
    """

    PAYLOAD_KEY: ClassVar[str] = "price_catalog"
    STATUS_KEY: ClassVar[str] = "price_catalog_status"
    AUTO_UPDATE_KEY: ClassVar[str] = "auto_price_updates"

    def __init__(self, database: Database) -> None:
        self._db = database
        self._cached: PriceCatalog | None = None

    async def status(self) -> PriceCatalogStatus:
        async with self._db.session() as s:
            row = await s.get(SettingEntry, self.STATUS_KEY)
        try:
            return PriceCatalogStatus.model_validate(row.value if row else {})
        except ValidationError:
            return PriceCatalogStatus()

    async def current(self) -> PriceCatalog:
        """The stored catalog, or the bundled one when none is stored or it cannot be read."""
        status = await self.status()
        if status.digest is None:
            return PriceCatalog.bundled()
        if self._cached is not None and self._cached.digest == status.digest:
            return self._cached
        async with self._db.session() as s:
            row = await s.get(SettingEntry, self.PAYLOAD_KEY)
        try:
            payload = row.value if row else {}
            catalog = PriceCatalog.from_providers(
                payload["providers"],
                fetched_at=datetime.fromisoformat(payload["fetched_at"]),
                digest=payload["digest"],
            )
        except (CatalogRejected, KeyError, TypeError, ValueError):
            # A newer genai-prices may not read an older stored format; the bundled copy is safe.
            log.warning("stored price catalog could not be read; using the bundled one")
            return PriceCatalog.bundled()
        self._cached = catalog
        return catalog

    async def save(self, raw: list[Any], catalog: PriceCatalog) -> PriceCatalogStatus:
        """Store a checked catalog and mark the refresh as successful."""
        assert catalog.fetched_at is not None and catalog.digest is not None
        status = (await self.status()).model_copy(
            update={
                "digest": catalog.digest,
                "fetched_at": catalog.fetched_at,
                "models": len(catalog.entries()),
                "last_attempt_at": catalog.fetched_at,
                "last_success_at": catalog.fetched_at,
                "last_error": None,
            }
        )
        payload = {
            "digest": catalog.digest,
            "fetched_at": catalog.fetched_at.isoformat(),
            "providers": raw,
        }
        async with self._db.session() as s:
            await self._put(s, self.PAYLOAD_KEY, payload)
            await self._put(s, self.STATUS_KEY, status.model_dump(mode="json"))
            await s.commit()
        self._cached = catalog
        return status

    async def mark_unchanged(self, at: datetime) -> PriceCatalogStatus:
        """The download matched what is stored: only the timestamps move."""
        status = (await self.status()).model_copy(
            update={"last_attempt_at": at, "last_success_at": at, "last_error": None}
        )
        return await self._save_status(status)

    async def record_failure(self, reason: str, at: datetime) -> PriceCatalogStatus:
        """Note a failed refresh; the stored catalog stays as it was."""
        status = (await self.status()).model_copy(
            update={"last_attempt_at": at, "last_error": reason[:300]}
        )
        return await self._save_status(status)

    async def auto_updates_enabled(self) -> bool:
        """On unless an admin stored `false` (air-gapped installs turn it off)."""
        async with self._db.session() as s:
            row = await s.get(SettingEntry, self.AUTO_UPDATE_KEY)
        return row is None or row.value is not False

    async def _save_status(self, status: PriceCatalogStatus) -> PriceCatalogStatus:
        async with self._db.session() as s:
            await self._put(s, self.STATUS_KEY, status.model_dump(mode="json"))
            await s.commit()
        return status

    @staticmethod
    async def _put(session: AsyncSession, key: str, value: Any) -> None:
        stmt = insert(SettingEntry).values(key=key, value=value)
        upsert = stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value})
        await session.execute(upsert)


class PriceCatalogFetcher:
    """Downloads the genai-prices data file.

    The address is pinned to the one the genai-prices package itself updates
    from, over https only, with no redirects, a time limit for the whole
    download and a cap on its (decompressed) size.
    """

    URL: ClassVar[str] = DEFAULT_UPDATE_URL
    MAX_BYTES: ClassVar[int] = 8 * 1024 * 1024
    TIMEOUT: ClassVar[httpx.Timeout] = httpx.Timeout(15.0, connect=5.0)
    DEADLINE_S: ClassVar[float] = 30.0

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not self.URL.startswith("https://"):
            raise ValueError("the price list must be fetched over https")
        self._transport = transport

    async def download(self) -> bytes:
        """The raw response body. Every failure becomes a short CatalogRejected."""
        try:
            async with asyncio.timeout(self.DEADLINE_S):
                return await self._download()
        except TimeoutError:
            raise CatalogRejected("The download timed out.") from None
        except httpx.HTTPError as exc:
            raise CatalogRejected(f"The download failed ({type(exc).__name__}).") from None

    async def _download(self) -> bytes:
        async with (
            httpx.AsyncClient(
                transport=self._transport,
                timeout=self.TIMEOUT,
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "scb-price-catalog"},
            ) as client,
            client.stream("GET", self.URL) as response,
        ):
            if response.status_code != 200:
                raise CatalogRejected(f"The price server answered HTTP {response.status_code}.")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > self.MAX_BYTES:
                raise CatalogRejected("The price list is larger than allowed.")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > self.MAX_BYTES:
                    raise CatalogRejected("The price list is larger than allowed.")
            return bytes(body)


class CatalogValidator:
    """Turns a downloaded body into a catalog, or refuses it.

    Beyond genai-prices' own schema it refuses non-finite, negative or absurd
    prices, model-name patterns that could hang the matcher, and lists that
    lost a provider or most of their models compared with the current one.
    """

    MAX_PER_MTOK: ClassVar[Decimal] = Decimal(10_000)  # the dearest real price is ~$600
    MIN_SHARE: ClassVar[float] = 0.5
    MAX_PATTERN: ClassVar[int] = 256
    MAX_OPEN_REPEATS: ClassVar[int] = 3  # real patterns use at most one
    # A repeated group like (a+)+ or (x|y)* can backtrack for ever.
    _REPEATED_GROUP: ClassVar[re.Pattern[str]] = re.compile(r"\)(?:[+*]|\{\d*,\d*\})")
    _OPEN_REPEAT: ClassVar[re.Pattern[str]] = re.compile(r"(?<!\\)[*+]|\{\d*,\}")

    def parse(
        self, body: bytes, reference: PriceCatalog, fetched_at: datetime
    ) -> tuple[list[Any], PriceCatalog]:
        raw = self._json(body)
        try:
            self._check_patterns(raw)
        except RecursionError:
            raise CatalogRejected("The price list is nested too deeply.") from None
        digest = hashlib.sha256(body).hexdigest()
        catalog = PriceCatalog.from_providers(raw, fetched_at=fetched_at, digest=digest)
        self._check_prices(catalog)
        self._check_coverage(catalog, reference)
        return raw, catalog

    @staticmethod
    def _json(body: bytes) -> list[Any]:
        def refuse(constant: str) -> None:
            raise CatalogRejected(f"The price list contains {constant}.")

        try:
            raw = json.loads(body, parse_constant=refuse)
        except CatalogRejected:
            raise
        except (ValueError, RecursionError):
            raise CatalogRejected("The price list is not valid JSON.") from None
        if not isinstance(raw, list) or not raw:
            raise CatalogRejected("The price list is empty or not a list of providers.")
        return raw

    def _check_patterns(self, raw: Any) -> None:
        for pattern in self._regexes(raw):
            if not isinstance(pattern, str) or len(pattern) > self.MAX_PATTERN:
                raise CatalogRejected("The price list has an oversized model pattern.")
            repeats = len(self._OPEN_REPEAT.findall(pattern))
            if self._REPEATED_GROUP.search(pattern) or repeats > self.MAX_OPEN_REPEATS:
                raise CatalogRejected("The price list has an unsafe model pattern.")
            try:
                re.compile(pattern)
            except re.error:
                raise CatalogRejected("The price list has a broken model pattern.") from None

    @classmethod
    def _regexes(cls, node: Any) -> Iterator[Any]:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "regex":
                    yield value
                else:
                    yield from cls._regexes(value)
        elif isinstance(node, list):
            for item in node:
                yield from cls._regexes(item)

    def _check_prices(self, catalog: PriceCatalog) -> None:
        for provider in catalog.providers:
            for model in provider.models:
                prices = model.prices
                options = [prices] if isinstance(prices, CatalogModelPrice) else prices
                for option in options:
                    price_set = option if isinstance(option, CatalogModelPrice) else option.prices
                    for value in self._values(price_set):
                        if not value.is_finite() or value < 0 or value > self.MAX_PER_MTOK:
                            raise CatalogRejected(
                                f"The price list has an impossible price for {model.id[:80]}."
                            )

    @staticmethod
    def _values(price_set: CatalogModelPrice) -> Iterator[Decimal]:
        for value in vars(price_set).values():
            if isinstance(value, Decimal):
                yield value
            elif isinstance(value, TieredPrices):
                yield value.base
                yield from (tier.price for tier in value.tiers)

    def _check_coverage(self, catalog: PriceCatalog, reference: PriceCatalog) -> None:
        new_kinds = {e.provider_kind for e in catalog.entries()}
        lost = {e.provider_kind for e in reference.entries()} - new_kinds
        if lost:
            names = ", ".join(sorted(k.value for k in lost))
            raise CatalogRejected(f"The price list has no prices for {names}.")
        if len(catalog.entries()) < len(reference.entries()) * self.MIN_SHARE:
            raise CatalogRejected(
                f"The price list only has {len(catalog.entries())} models "
                f"(the current one has {len(reference.entries())})."
            )


class PriceCatalogUpdater:
    """Refreshes the stored catalog and the `default` rows of the price table.

    The worker calls `refresh_if_due` on a schedule; the dashboard's
    "Refresh now" calls `refresh` directly. Manual prices are never touched.
    """

    def __init__(
        self,
        store: PriceCatalogStore,
        table: PriceTable,
        clock: Clock,
        fetcher: PriceCatalogFetcher | None = None,
        interval: timedelta = timedelta(days=1),
    ) -> None:
        self._store = store
        self._table = table
        self._clock = clock
        self._fetcher = fetcher or PriceCatalogFetcher()
        self._validator = CatalogValidator()
        self._interval = interval
        self._checked_since_start = False

    async def refresh(self) -> PriceCatalogStatus:
        """One download attempt now. Bad data is recorded, never raised."""
        now = self._clock.now()
        reference = await self._store.current()
        try:
            body = await self._fetcher.download()
            raw, catalog = self._validator.parse(body, reference, now)
        except CatalogRejected as exc:
            log.warning("price catalog refresh refused: %s", exc)
            return await self._store.record_failure(str(exc), now)
        if catalog.digest == reference.digest:
            return await self._store.mark_unchanged(now)
        status = await self._store.save(raw, catalog)
        await self._table.import_catalog(catalog, existing_only=True)
        log.info("price catalog refreshed: %s models", status.models)
        return status

    async def refresh_if_due(self) -> bool:
        """The scheduled entry point: once after start-up, then every `interval`.
        Does nothing while automatic updates are turned off. True when it fetched."""
        if not await self._store.auto_updates_enabled():
            return False
        last = (await self._store.status()).last_attempt_at
        due = (
            not self._checked_since_start
            or last is None
            or self._clock.now() - last >= self._interval
        )
        self._checked_since_start = True
        if due:
            await self.refresh()
        return due
