"""Providers (sealed credentials), the price table and install-wide settings."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID, uuid4

from scb_core.crypto import DecryptionError, SecretBox, SigningKeyRing
from scb_core.db import Database
from scb_core.db.enums import PriceSource, ProviderKind
from scb_core.db.models import Bot, ModelPrice, Provider, SettingEntry, SigningKeyRecord
from scb_core.settings import AppSettings
from sqlalchemy import String, cast, select, update
from sqlalchemy.dialects.postgresql import insert

from ..errors import Conflict, NotFound, Unavailable
from ..ports import Clock, ProviderProbe
from ..schemas.common import Page, PageParams
from ..schemas.providers import (
    EnvironmentInfo,
    ImportDefaultsOut,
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
    """Providers table. Credentials are sealed to the row and never leave this class."""

    def __init__(self, database: Database, box: SecretBox, probe: ProviderProbe) -> None:
        self._db = database
        self._box = box
        self._probe = probe

    @staticmethod
    def _context(provider_id: UUID) -> bytes:
        return b"providers:" + str(provider_id).encode()

    def _seal(self, provider_id: UUID, credentials: dict[str, str]) -> bytes:
        return self._box.seal(json.dumps(credentials).encode(), self._context(provider_id))

    def _field_names(self, row: Provider) -> list[str]:
        try:
            opened = json.loads(self._box.open(row.credentials, self._context(row.id)))
        except (DecryptionError, ValueError):
            return []
        return sorted(opened)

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


class DefaultPriceSource(Protocol):
    """Where built-in prices come from (the data Pydantic AI uses for cost figures)."""

    def prices(self) -> list[PriceUpsert]: ...


class SqlPriceService:
    """The `model_prices` table."""

    def __init__(self, database: Database, defaults: DefaultPriceSource) -> None:
        self._db = database
        self._defaults = defaults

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

    async def _upsert(self, s: Any, body: PriceUpsert, source: PriceSource) -> ModelPrice:
        values = {
            "provider_kind": ProviderKind(body.provider_kind),
            "model_name": body.model_name,
            "input_per_mtok": body.input_per_mtok,
            "output_per_mtok": body.output_per_mtok,
            "cache_read_per_mtok": body.cache_read_per_mtok,
            "cache_write_per_mtok": body.cache_write_per_mtok,
            "source": source,
        }
        stmt = (
            insert(ModelPrice)
            .values(id=uuid4(), **values)
            .on_conflict_do_update(index_elements=["provider_kind", "model_name"], set_=values)
            .returning(ModelPrice)
        )
        row: ModelPrice = (await s.execute(stmt)).scalar_one()
        return row

    async def upsert(self, body: PriceUpsert) -> PriceOut:
        async with self._db.session() as s:
            row = await self._upsert(s, body, PriceSource.MANUAL)
            await s.commit()
            return self._out(row)

    async def delete(self, price_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(ModelPrice, price_id)
            if row is None:
                raise NotFound("Price not found.")
            await s.delete(row)
            await s.commit()

    async def import_defaults(self) -> ImportDefaultsOut:
        added = updated = kept = 0
        async with self._db.session() as s:
            existing = {
                (r.provider_kind.value, r.model_name): r.source
                for r in await s.scalars(select(ModelPrice))
            }
            for price in self._defaults.prices():
                source = existing.get((price.provider_kind, price.model_name))
                if source is PriceSource.MANUAL:
                    kept += 1
                    continue
                await self._upsert(s, price, PriceSource.DEFAULT)
                if source is None:
                    added += 1
                else:
                    updated += 1
            await s.commit()
        return ImportDefaultsOut(added=added, updated=updated, kept_manual=kept)


class SqlSettingsService:
    """Install-wide settings in the `settings` table, plus read-only environment facts."""

    KEYS = ("gateway_policy", "answer_mode", "test_spend_cap_usd", "defaults")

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
            test_spend_cap_usd=Decimal(str(rows.get("test_spend_cap_usd", "1.00"))),
            defaults=SettingsDefaults.model_validate(rows.get("defaults", {})),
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
        async with self._db.session() as s:
            for key, value in values.items():
                stmt = insert(SettingEntry).values(key=key, value=value)
                await s.execute(
                    stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value})
                )
            await s.commit()
        return await self.get()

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


class NoDefaultPrices:
    """Placeholder until the pricing data source (Pydantic AI / genai-prices) is wired."""

    def prices(self) -> list[PriceUpsert]:
        raise Unavailable("Built-in prices are not available in this build.")
