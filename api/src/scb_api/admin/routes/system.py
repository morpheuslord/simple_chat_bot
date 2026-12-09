"""Admins, settings and the overview page."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import Request

from ..auth_service import AdminAccountService
from ..ports import AdminRecord, OverviewService, SettingsService
from ..schemas.auth import AdminCreate, AdminOut, AdminUpdate
from ..schemas.common import Page
from ..schemas.providers import OverviewOut, RotateOut, SettingsOut, SettingsPatch
from ..security.audit import AuditRecorder
from .base import RouteGroup


class AdminRoutes(RouteGroup):
    def __init__(self, audit: AuditRecorder, accounts: AdminAccountService) -> None:
        super().__init__(audit)
        self._accounts = accounts
        r = self.router
        r.add_api_route("/admins", self.list_admins, methods=["GET"], response_model=Page[AdminOut])
        r.add_api_route(
            "/admins", self.create_admin, methods=["POST"], response_model=AdminOut, status_code=201
        )
        r.add_api_route(
            "/admins/{admin_id}", self.update_admin, methods=["PATCH"], response_model=AdminOut
        )
        r.add_api_route(
            "/admins/{admin_id}/reset-totp", self.reset_totp, methods=["POST"], status_code=204
        )
        r.add_api_route(
            "/admins/{admin_id}", self.delete_admin, methods=["DELETE"], status_code=204
        )

    async def list_admins(self) -> Page[AdminOut]:
        return Page[AdminOut](items=await self._accounts.list())

    async def create_admin(self, body: AdminCreate, request: Request) -> AdminOut:
        out = await self._accounts.create(body.email, body.password)
        await self._audit.record(request, "admin.create", target_id=out.id)
        return out

    async def update_admin(self, admin_id: UUID, body: AdminUpdate, request: Request) -> AdminOut:
        actor: AdminRecord = request.state.admin
        out = await self._accounts.update(actor, admin_id, body)
        await self._audit.record(
            request, "admin.update", target_id=admin_id, fields=sorted(body.model_fields_set)
        )
        return out

    async def reset_totp(self, admin_id: UUID, request: Request) -> None:
        await self._accounts.reset_totp(admin_id)
        await self._audit.record(request, "admin.reset_totp", target_id=admin_id)

    async def delete_admin(self, admin_id: UUID, request: Request) -> None:
        actor: AdminRecord = request.state.admin
        await self._accounts.delete(actor, admin_id)
        await self._audit.record(request, "admin.delete", target_id=admin_id)


class SettingsRoutes(RouteGroup):
    def __init__(
        self, audit: AuditRecorder, settings: SettingsService, overview: OverviewService
    ) -> None:
        super().__init__(audit)
        self._settings = settings
        self._overview = overview
        r = self.router
        r.add_api_route("/settings", self.get_settings, methods=["GET"], response_model=SettingsOut)
        r.add_api_route(
            "/settings", self.patch_settings, methods=["PATCH"], response_model=SettingsOut
        )
        r.add_api_route(
            "/settings/signing-keys/rotate", self.rotate, methods=["POST"], response_model=RotateOut
        )
        r.add_api_route("/overview", self.overview, methods=["GET"], response_model=OverviewOut)

    async def get_settings(self) -> SettingsOut:
        return await self._settings.get()

    async def patch_settings(self, body: SettingsPatch, request: Request) -> SettingsOut:
        out = await self._settings.patch(body)
        await self._audit.record(request, "settings.update", fields=sorted(body.model_fields_set))
        return out

    async def rotate(self, request: Request) -> RotateOut:
        out = await self._settings.rotate_signing_keys()
        await self._audit.record(request, "settings.rotate_signing_keys")
        return out

    async def overview(
        self,
        range: Literal["24h", "7d", "30d"] = "24h",
        bot_id: UUID | None = None,
    ) -> OverviewOut:
        return await self._overview.overview(range, bot_id)
