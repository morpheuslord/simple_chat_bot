"""Providers (write-only credentials) and the model price table."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query, Request
from scb_core.db.enums import AdminArea

from ..errors import ValidationFailed
from ..ports import PriceService, ProviderService
from ..schemas.common import Page, PageParams, ProviderKind, page_params
from ..schemas.providers import (
    CatalogModelOut,
    ImportDefaultsOut,
    ModelInUseOut,
    PriceCatalogOut,
    PriceOut,
    PriceUpsert,
    ProviderCreate,
    ProviderOut,
    ProviderPatch,
    ProviderTestOut,
)
from ..security.audit import AuditRecorder
from .base import RouteGroup

Paging = Annotated[PageParams, Depends(page_params)]


class ProviderRoutes(RouteGroup):
    area = AdminArea.PROVIDERS

    def __init__(self, audit: AuditRecorder, providers: ProviderService, prices: PriceService):
        super().__init__(audit)
        self._providers = providers
        self._prices = prices
        r = self.router
        r.add_api_route(
            "/providers", self.list_providers, methods=["GET"], response_model=Page[ProviderOut]
        )
        r.add_api_route(
            "/providers",
            self.create_provider,
            methods=["POST"],
            response_model=ProviderOut,
            status_code=201,
        )
        r.add_api_route(
            "/providers/{provider_id}",
            self.update_provider,
            methods=["PATCH"],
            response_model=ProviderOut,
        )
        r.add_api_route(
            "/providers/{provider_id}", self.delete_provider, methods=["DELETE"], status_code=204
        )
        r.add_api_route(
            "/providers/{provider_id}/test",
            self.test_provider,
            methods=["POST"],
            response_model=ProviderTestOut,
        )
        r.add_api_route("/prices", self.list_prices, methods=["GET"], response_model=Page[PriceOut])
        r.add_api_route("/prices", self.upsert_price, methods=["PUT"], response_model=PriceOut)
        r.add_api_route(
            "/prices/import-defaults",
            self.import_defaults,
            methods=["POST"],
            response_model=ImportDefaultsOut,
        )
        r.add_api_route(
            "/prices/catalog", self.catalog_status, methods=["GET"], response_model=PriceCatalogOut
        )
        r.add_api_route(
            "/prices/catalog/refresh",
            self.refresh_catalog,
            methods=["POST"],
            response_model=PriceCatalogOut,
        )
        r.add_api_route(
            "/prices/catalog/models",
            self.catalog_models,
            methods=["GET"],
            response_model=Page[CatalogModelOut],
        )
        r.add_api_route(
            "/prices/in-use", self.in_use, methods=["GET"], response_model=Page[ModelInUseOut]
        )
        r.add_api_route(
            "/prices/{price_id}", self.delete_price, methods=["DELETE"], status_code=204
        )
        r.add_api_route(
            "/prices/{price_id}/revert",
            self.revert_price,
            methods=["POST"],
            response_model=PriceOut,
        )

    async def list_providers(self) -> Page[ProviderOut]:
        return await self._providers.list()

    async def create_provider(self, body: ProviderCreate, request: Request) -> ProviderOut:
        try:
            body.check_kind_rules()
        except ValueError as exc:
            raise ValidationFailed(
                str(exc), fields=[{"path": "body.credentials", "message": str(exc)}]
            ) from None
        out = await self._providers.create(body)
        await self._audit.record(
            request,
            "provider.create",
            provider_id=out.id,
            kind=out.kind,
            fields=sorted(body.credentials),
        )
        return out

    async def update_provider(
        self, provider_id: UUID, body: ProviderPatch, request: Request
    ) -> ProviderOut:
        out = await self._providers.update(provider_id, body)
        await self._audit.record(
            request,
            "provider.update",
            provider_id=provider_id,
            fields=sorted(body.model_fields_set),
        )
        return out

    async def delete_provider(self, provider_id: UUID, request: Request) -> None:
        await self._providers.delete(provider_id)
        await self._audit.record(request, "provider.delete", provider_id=provider_id)

    async def test_provider(self, provider_id: UUID, request: Request) -> ProviderTestOut:
        out = await self._providers.test(provider_id)
        await self._audit.record(request, "provider.test", provider_id=provider_id, ok=out.ok)
        return out

    async def list_prices(
        self,
        page: Paging,
        provider_kind: ProviderKind | None = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
    ) -> Page[PriceOut]:
        return await self._prices.list(provider_kind, q, page)

    async def upsert_price(self, body: PriceUpsert, request: Request) -> PriceOut:
        out = await self._prices.upsert(body)
        await self._audit.record(
            request, "price.upsert", model=f"{body.provider_kind}/{body.model_name}"
        )
        return out

    async def delete_price(self, price_id: UUID, request: Request) -> None:
        await self._prices.delete(price_id)
        await self._audit.record(request, "price.delete", price_id=price_id)

    async def import_defaults(self, request: Request) -> ImportDefaultsOut:
        out = await self._prices.import_defaults()
        await self._audit.record(
            request, "price.import_defaults", added=out.added, updated=out.updated
        )
        return out

    async def revert_price(self, price_id: UUID, request: Request) -> PriceOut:
        out = await self._prices.revert(price_id)
        await self._audit.record(
            request, "price.revert", model=f"{out.provider_kind}/{out.model_name}"
        )
        return out

    async def catalog_status(self) -> PriceCatalogOut:
        return await self._prices.catalog_status()

    async def refresh_catalog(self, request: Request) -> PriceCatalogOut:
        """Fetches the latest genai-prices data right here; api-admin has egress."""
        out = await self._prices.refresh_catalog()
        await self._audit.record(
            request, "price.catalog_refresh", ok=out.last_error is None, models=out.models
        )
        return out

    async def catalog_models(
        self,
        provider_kind: ProviderKind | None = None,
        q: Annotated[str | None, Query(max_length=100)] = None,
    ) -> Page[CatalogModelOut]:
        return Page[CatalogModelOut](items=await self._prices.catalog_models(provider_kind, q))

    async def in_use(self) -> Page[ModelInUseOut]:
        return Page[ModelInUseOut](items=await self._prices.in_use())
