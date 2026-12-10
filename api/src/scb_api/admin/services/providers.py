"""Providers (sealed credentials), the price table and install-wide settings."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar, Literal
from uuid import UUID, uuid4

from pydantic_ai import Agent
from pydantic_ai.usage import UsageLimits
from scb_core.bots import BotRepository, ModelRef
from scb_core.crypto import DecryptionError, SigningKeyRing
from scb_core.db import Database
from scb_core.db.enums import PriceSource, ProviderKind, UsageStage
from scb_core.db.models import (
    Bot,
    ModelPrice,
    Provider,
    SettingEntry,
    SigningKeyRecord,
    StageUsage,
)
from scb_core.llm import (
    ModelCallLimits,
    ModelFactory,
    ModelPriceEntry,
    ModelUnavailable,
    PriceCatalog,
    PriceCatalogStore,
    PriceCatalogUpdater,
    PriceTable,
    ProviderCredentials,
    ProviderCredentialSealer,
    TokenPrice,
)
from scb_core.pipeline import DailySpendLedger
from scb_core.settings import AppSettings
from sqlalchemy import String, cast, select, update
from sqlalchemy.dialects.postgresql import insert

from ..errors import Conflict, NotFound
from ..ports import Clock, ProviderProbe
from ..schemas.common import Page, PageParams
from ..schemas.providers import (
    CatalogModelOut,
    EnvironmentInfo,
    ImportDefaultsOut,
    ModelInUseOut,
    PriceCatalogOut,
    PriceOut,
    PriceUpsert,
    ProviderCreate,
    ProviderOut,
    ProviderPatch,
    ProviderTestOut,
    RotateOut,
    SettingsDefaults,
    SettingsOut,
    SettingsPatch,
)
from .paging import OffsetPager
from .policy import PolicyMapper


class SqlProviderService:
    """Providers table. Credentials are sealed to the row and never leave this class.

    Sealing goes through the model layer's `ProviderCredentialSealer`, so what
    is written here is exactly what `ProviderStore` opens for `ModelFactory`.
    """

    def __init__(
        self, database: Database, sealer: ProviderCredentialSealer, probe: ProviderProbe
    ) -> None:
        self._db = database
        self._sealer = sealer
        self._probe = probe

    def _seal(self, provider_id: UUID, credentials: dict[str, str]) -> bytes:
        return self._sealer.seal(provider_id, ProviderCredentials.model_validate(credentials))

    def _field_names(self, row: Provider) -> list[str]:
        try:
            return self._sealer.open(row.id, row.credentials).field_names()
        except (DecryptionError, ValueError):
            return []

    def _out(self, row: Provider) -> ProviderOut:
        fields = self._field_names(row)
        return ProviderOut(
            id=row.id,
            name=row.name,
            kind=row.kind.value,
            base_url=row.base_url,
            enabled=row.enabled,
            credentials_set=bool(fields),
            credential_fields_set=fields,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def list(self) -> Page[ProviderOut]:
        async with self._db.session() as s:
            rows = await s.scalars(select(Provider).order_by(Provider.created_at, Provider.id))
            return Page[ProviderOut](items=[self._out(r) for r in rows])

    async def create(self, body: ProviderCreate) -> ProviderOut:
        provider_id = uuid4()
        row = Provider(
            id=provider_id,
            name=body.name,
            kind=ProviderKind(body.kind),
            base_url=body.base_url,
            credentials=self._seal(provider_id, body.credentials),
            enabled=body.enabled,
        )
        async with self._db.session() as s:
            s.add(row)
            await s.commit()
            await s.refresh(row)
        return self._out(row)

    async def update(self, provider_id: UUID, body: ProviderPatch) -> ProviderOut:
        async with self._db.session() as s:
            row = await s.get(Provider, provider_id, with_for_update=True)
            if row is None:
                raise NotFound("Provider not found.")
            if body.name is not None:
                row.name = body.name
            if body.base_url is not None:
                row.base_url = body.base_url
            if body.enabled is not None:
                row.enabled = body.enabled
            if body.credentials is not None:
                row.credentials = self._seal(provider_id, body.credentials)
            await s.commit()
            await s.refresh(row)
        return self._out(row)

    async def delete(self, provider_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(Provider, provider_id)
            if row is None:
                raise NotFound("Provider not found.")
            used = await s.scalar(
                select(Bot.id).where(cast(Bot.config, String).contains(str(provider_id))).limit(1)
            )
            if used is not None:
                raise Conflict("A bot still uses this provider.")
            await s.delete(row)
            await s.commit()

    async def test(self, provider_id: UUID) -> ProviderTestOut:
        async with self._db.session() as s:
            if await s.get(Provider, provider_id) is None:
                raise NotFound("Provider not found.")
        return await self._probe.probe(provider_id)


class ModelProbe:
    """`POST /providers/{id}/test`: one tiny live call through `ModelFactory`.

    The model is the one a bot already uses with this provider, else a small
    default for the provider kind. The answer says whether that model can
    run with thinking off (single-pass mode). Failures come back as a short
    reason naming the error type only, never its text, so no secret leaks.
    """

    PROMPT: ClassVar[str] = "Reply with the single word OK."
    LIMITS: ClassVar[ModelCallLimits] = ModelCallLimits(max_output_tokens=16, timeout_s=15)
    DEFAULT_MODELS: ClassVar[dict[ProviderKind, str]] = {
        ProviderKind.OPENAI: "gpt-4.1-nano",
        ProviderKind.ANTHROPIC: "claude-haiku-4-5",
        ProviderKind.GOOGLE: "gemini-2.5-flash-lite",
        ProviderKind.GROQ: "llama-3.1-8b-instant",
        ProviderKind.MISTRAL: "mistral-small-latest",
        ProviderKind.OPENROUTER: "openai/gpt-4.1-nano",
        ProviderKind.BEDROCK: "amazon.nova-micro-v1:0",
    }

    def __init__(self, database: Database, bots: BotRepository, factory: ModelFactory) -> None:
        self._db = database
        self._bots = bots
        self._factory = factory

    async def probe(self, provider_id: UUID) -> ProviderTestOut:
        async with self._db.session() as s:
            row = await s.get(Provider, provider_id)
        if row is None:
            raise NotFound("Provider not found.")
        model_name = await self._model_for(provider_id) or self.DEFAULT_MODELS.get(row.kind)
        if model_name is None:
            return ProviderTestOut(
                ok=False, latency_ms=0, detail="Choose a model for this provider on a bot first."
            )
        ref = ModelRef(provider_id=provider_id, model_name=model_name)
        started = time.perf_counter()
        try:
            built = await self._factory.build(ref, self.LIMITS, require_single_pass=False)
            await Agent(built.model, output_type=str).run(
                self.PROMPT, usage_limits=UsageLimits(request_limit=1)
            )
        except ModelUnavailable:
            return ProviderTestOut(
                ok=False, latency_ms=0, detail="The provider is disabled or not set up fully."
            )
        except Exception as exc:  # any SDK or network error; only its type is reported
            return ProviderTestOut(
                ok=False, latency_ms=self._ms(started), detail=f"{model_name}: {type(exc).__name__}"
            )
        note = "" if built.primary.single_pass_capable else " (can't turn thinking off)"
        return ProviderTestOut(ok=True, latency_ms=self._ms(started), detail=model_name + note)

    async def _model_for(self, provider_id: UUID) -> str | None:
        for bot in await self._bots.list():
            models = bot.config.models
            refs = (models.answer, models.judge, models.fallback) if models else ()
            for ref in refs:
                if ref is not None and ref.provider_id == provider_id:
                    return ref.model_name
        return None

    @staticmethod
    def _ms(started: float) -> int:
        return int((time.perf_counter() - started) * 1000)


class SqlPriceService:
    """The `model_prices` table, the genai-prices catalog behind it, and which
    models in use have a price.

    Rows are written through core's `PriceTable`, the same code the worker's
    scheduled refresh uses, so both keep one rule: a manual price is never
    overwritten by catalog data.
    """

    USAGE_WINDOW: ClassVar[timedelta] = timedelta(days=30)
    SUGGESTIONS: ClassVar[int] = 20

    def __init__(
        self,
        database: Database,
        table: PriceTable,
        catalogs: PriceCatalogStore,
        updater: PriceCatalogUpdater,
        bots: BotRepository,
        clock: Clock,
    ) -> None:
        self._db = database
        self._table = table
        self._catalogs = catalogs
        self._updater = updater
        self._bots = bots
        self._clock = clock

    @staticmethod
    def _out(row: ModelPrice) -> PriceOut:
        return PriceOut(
            id=row.id,
            provider_kind=row.provider_kind.value,
            model_name=row.model_name,
            input_per_mtok=row.input_per_mtok,
            output_per_mtok=row.output_per_mtok,
            cache_read_per_mtok=row.cache_read_per_mtok,
            cache_write_per_mtok=row.cache_write_per_mtok,
            source=row.source.value,
        )

    async def list(
        self, provider_kind: str | None, q: str | None, page: PageParams
    ) -> Page[PriceOut]:
        query = select(ModelPrice).order_by(ModelPrice.provider_kind, ModelPrice.model_name)
        if provider_kind:
            query = query.where(ModelPrice.provider_kind == ProviderKind(provider_kind))
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            query = query.where(ModelPrice.model_name.ilike(f"%{escaped}%", escape="\\"))
        query = query.offset(OffsetPager.start(page)).limit(page.limit + 1)
        async with self._db.session() as s:
            rows = await s.scalars(query)
            return OffsetPager.build([self._out(r) for r in rows], page)

    async def upsert(self, body: PriceUpsert) -> PriceOut:
        entry = ModelPriceEntry(
            provider_kind=ProviderKind(body.provider_kind),
            model_name=body.model_name,
            price=TokenPrice(
                input_per_mtok=body.input_per_mtok,
                output_per_mtok=body.output_per_mtok,
                cache_read_per_mtok=body.cache_read_per_mtok,
                cache_write_per_mtok=body.cache_write_per_mtok,
                source=PriceSource.MANUAL,
            ),
        )
        async with self._db.session() as s:
            row = await PriceTable.upsert(s, entry)
            assert row is not None  # a manual price always replaces what is there
            await s.commit()
        self._table.invalidate()
        return self._out(row)

    async def delete(self, price_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(ModelPrice, price_id)
            if row is None:
                raise NotFound("Price not found.")
            await s.delete(row)
            await s.commit()
        self._table.invalidate()

    async def revert(self, price_id: UUID) -> PriceOut:
        """Drop a manual override: the row goes back to the catalog price."""
        catalog = await self._table.catalog()
        async with self._db.session() as s:
            row = await s.get(ModelPrice, price_id, with_for_update=True)
            if row is None:
                raise NotFound("Price not found.")
            price = catalog.price(row.provider_kind, row.model_name)
            if price is None:
                raise Conflict(
                    "genai-prices has no price for this model, so it would have none. "
                    "Keep the manual price or delete it."
                )
            entry = ModelPriceEntry(
                provider_kind=row.provider_kind, model_name=row.model_name, price=price
            )
            for column, value in PriceTable.row_values(entry).items():
                setattr(row, column, value)
            await s.commit()
            await s.refresh(row)
        self._table.invalidate()
        return self._out(row)

    async def import_defaults(self) -> ImportDefaultsOut:
        result = await self._table.import_catalog(await self._table.catalog())
        return ImportDefaultsOut(**result.model_dump())

    async def catalog_status(self) -> PriceCatalogOut:
        status = await self._catalogs.status()
        catalog = await self._table.catalog()
        return PriceCatalogOut(
            auto_update=await self._catalogs.auto_updates_enabled(),
            origin="bundled" if catalog.is_bundled else "remote",
            bundled_version=PriceCatalog.bundled_version(),
            fetched_at=catalog.fetched_at,
            models=len(catalog.entries()),
            last_attempt_at=status.last_attempt_at,
            last_success_at=status.last_success_at,
            last_error=status.last_error,
        )

    async def refresh_catalog(self) -> PriceCatalogOut:
        """Fetch the latest genai-prices data now (the worker does this daily)."""
        await self._updater.refresh()
        self._table.invalidate()
        return await self.catalog_status()

    async def catalog_models(
        self, provider_kind: str | None, q: str | None
    ) -> Sequence[CatalogModelOut]:
        """Catalog models whose name contains `q`, for the price form's suggestions."""
        needle = (q or "").strip().lower()
        catalog = await self._table.catalog()
        matches = [
            e
            for e in catalog.entries()
            if (not provider_kind or e.provider_kind.value == provider_kind)
            and needle in e.model_name.lower()
        ]
        matches.sort(key=lambda e: (len(e.model_name), e.model_name))
        return [
            CatalogModelOut(
                provider_kind=e.provider_kind.value,
                model_name=e.model_name,
                input_per_mtok=e.price.input_per_mtok,
                output_per_mtok=e.price.output_per_mtok,
            )
            for e in matches[: self.SUGGESTIONS]
        ]

    async def in_use(self) -> Sequence[ModelInUseOut]:
        """Every model a bot is set to use or recent traffic ran, with its price source."""
        used: dict[tuple[str, str], list[str]] = {}
        since = self._clock.now() - self.USAGE_WINDOW
        async with self._db.session() as s:
            kinds = {p.id: p.kind.value for p in await s.scalars(select(Provider))}
            rows = {
                (r.provider_kind.value, r.model_name): r.id
                for r in await s.scalars(select(ModelPrice))
            }
            recent = await s.execute(
                select(StageUsage.provider_kind, StageUsage.model_name)
                .where(
                    StageUsage.created_at >= since,
                    StageUsage.stage != UsageStage.EMBED_QUERY,
                )
                .distinct()
            )
            for kind, model in recent.all():
                used.setdefault((kind, model), [])
        for bot in await self._bots.list():
            models = bot.config.models
            for ref in (models.answer, models.judge, models.fallback) if models else ():
                if ref is not None and ref.provider_id in kinds:
                    names = used.setdefault((kinds[ref.provider_id], ref.model_name), [])
                    if bot.name not in names:
                        names.append(bot.name)
        book = await self._table.book()
        out = []
        for (kind, model), bots in sorted(used.items()):
            price = book.price(kind, model)
            state: Literal["auto", "manual", "missing"] = (
                "missing"
                if price is None
                else "manual"
                if price.source is PriceSource.MANUAL
                else "auto"
            )
            out.append(
                ModelInUseOut(
                    provider_kind=kind,
                    model_name=model,
                    state=state,
                    price_id=rows.get((kind, model)),
                    input_per_mtok=price.input_per_mtok if price else None,
                    output_per_mtok=price.output_per_mtok if price else None,
                    bots=bots,
                )
            )
        return out


class SqlSettingsService:
    """Install-wide settings in the `settings` table, plus read-only environment facts."""

    KEYS = (
        "gateway_policy",
        "answer_mode",
        "test_spend_cap_usd",
        "defaults",
        "require_totp",
        PriceCatalogStore.AUTO_UPDATE_KEY,
    )

    def __init__(
        self,
        database: Database,
        env: AppSettings,
        keys: SigningKeyRing,
        clock: Clock,
    ) -> None:
        self._db = database
        self._env = env
        self._keys = keys
        self._clock = clock

    def _environment(self) -> EnvironmentInfo:
        e = self._env
        return EnvironmentInfo(
            chat_domain=e.chat_domain,
            retention_days=e.retention_days,
            turnstile_site_key=e.turnstile_site_key or "",
            turnstile_secret_set=e.turnstile_secret_key is not None,
            master_key_set=bool(e.app_master_key.get_secret_value()),
            cloudflare_access_enabled=e.cf_access_enabled,
        )

    async def get(self) -> SettingsOut:
        async with self._db.session() as s:
            rows = {
                r.key: r.value
                for r in await s.scalars(
                    select(SettingEntry).where(SettingEntry.key.in_(self.KEYS))
                )
            }
        return SettingsOut(
            gateway_policy=PolicyMapper.to_form(rows.get("gateway_policy")),
            answer_mode=rows.get("answer_mode", "single_pass"),
            test_spend_cap_usd=Decimal(
                str(rows.get("test_spend_cap_usd", DailySpendLedger.DEFAULT_TEST_CAP_USD))
            ),
            defaults=SettingsDefaults.model_validate(rows.get("defaults", {})),
            require_totp=rows.get("require_totp") is True,
            auto_price_updates=rows.get(PriceCatalogStore.AUTO_UPDATE_KEY) is not False,
            environment=self._environment(),
        )

    async def patch(self, body: SettingsPatch) -> SettingsOut:
        values: dict[str, Any] = {}
        if body.gateway_policy is not None:
            async with self._db.session() as s:
                row = await s.get(SettingEntry, "gateway_policy")
            values["gateway_policy"] = PolicyMapper.to_stored(
                row.value if row else None, body.gateway_policy
            )
        if body.answer_mode is not None:
            values["answer_mode"] = body.answer_mode
        if body.test_spend_cap_usd is not None:
            values["test_spend_cap_usd"] = format(body.test_spend_cap_usd, "f")
        if body.defaults is not None:
            values["defaults"] = body.defaults.model_dump(mode="json")
        if body.require_totp is not None:
            values["require_totp"] = body.require_totp
        if body.auto_price_updates is not None:
            values[PriceCatalogStore.AUTO_UPDATE_KEY] = body.auto_price_updates
        async with self._db.session() as s:
            for key, value in values.items():
                stmt = insert(SettingEntry).values(key=key, value=value)
                await s.execute(
                    stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value})
                )
            await s.commit()
        return await self.get()

    async def totp_required_for_all(self) -> bool:
        async with self._db.session() as s:
            row = await s.get(SettingEntry, "require_totp")
        # Only a stored `true` turns it on; a missing or odd value means off.
        return row is not None and row.value is True

    async def rotate_signing_keys(self) -> RotateOut:
        """Retire the active key; the ring then creates a fresh one on first use."""
        now: datetime = self._clock.now()
        async with self._db.session() as s:
            await s.execute(
                update(SigningKeyRecord)
                .where(SigningKeyRecord.retired_at.is_(None))
                .values(retired_at=now)
            )
            await s.commit()
        await self._keys.current()
        return RotateOut(rotated_at=now)
