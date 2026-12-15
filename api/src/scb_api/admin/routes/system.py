"""Admins, settings, remote access and the overview page."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import Request
from scb_core.db.enums import AccessLevel, AdminArea

from ..auth_service import AdminAccountService
from ..ports import AdminRecord, OverviewService, SettingsService
from ..schemas.auth import AdminCreate, AdminOut, AdminUpdate
from ..schemas.common import Page
from ..schemas.providers import OverviewOut, RotateOut, SettingsOut, SettingsPatch
from ..schemas.remote_access import RemoteAccessIn, RemoteAccessOut
from ..security.audit import AuditRecorder
from ..security.client import ClientIp
from ..security.cookies import CookiePolicy
from ..services.remote_access import RemoteAccessService
from .base import RouteGroup


class AdminRoutes(RouteGroup):
    area = AdminArea.USERS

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
        actor: AdminRecord = request.state.admin
        out = await self._accounts.create(actor, body)
        await self._audit.record(request, "admin.create", target_id=out.id, **self._access_of(out))
        return out

    async def update_admin(self, admin_id: UUID, body: AdminUpdate, request: Request) -> AdminOut:
        actor: AdminRecord = request.state.admin
        out = await self._accounts.update(actor, admin_id, body)
        await self._audit.record(
            request,
            "admin.update",
            target_id=admin_id,
            fields=sorted(body.model_fields_set),
            is_active=out.is_active,
            **self._access_of(out),
        )
        return out

    async def reset_totp(self, admin_id: UUID, request: Request) -> None:
        actor: AdminRecord = request.state.admin
        await self._accounts.reset_totp(actor, admin_id)
        await self._audit.record(request, "admin.reset_totp", target_id=admin_id)

    @staticmethod
    def _access_of(user: AdminOut) -> dict[str, Any]:
        """The role, effective access and two-factor rule, as plain JSON for the audit row."""
        # Not called totp_*: the recorder hides any detail whose name mentions totp.
        return {
            **user.model_dump(mode="json", include={"role", "permissions"}),
            "two_factor_required": user.totp_required,
        }

    async def delete_admin(self, admin_id: UUID, request: Request) -> None:
        actor: AdminRecord = request.state.admin
        await self._accounts.delete(actor, admin_id)
        await self._audit.record(request, "admin.delete", target_id=admin_id)


class SettingsRoutes(RouteGroup):
    area = AdminArea.SETTINGS

    def __init__(
        self,
        audit: AuditRecorder,
        settings: SettingsService,
        overview: OverviewService,
        accounts: AdminAccountService,
    ) -> None:
        super().__init__(audit)
        self._settings = settings
        self._overview = overview
        self._accounts = accounts
        r = self.router
        r.add_api_route("/settings", self.get_settings, methods=["GET"], response_model=SettingsOut)
        r.add_api_route(
            "/settings", self.patch_settings, methods=["PATCH"], response_model=SettingsOut
        )
        r.add_api_route(
            "/settings/signing-keys/rotate", self.rotate, methods=["POST"], response_model=RotateOut
        )
        # The overview is mostly traffic, so it is read with access to requests.
        r.add_api_route(
            "/overview",
            self.overview,
            methods=["GET"],
            response_model=OverviewOut,
            area=AdminArea.REQUESTS,
        )

    async def get_settings(self) -> SettingsOut:
        return await self._settings.get()

    async def patch_settings(self, body: SettingsPatch, request: Request) -> SettingsOut:
        # Only switching "two-factor for everyone" on (not re-saving it) signs people out.
        turning_on = body.require_totp is True and not await self._settings.totp_required_for_all()
        if turning_on:
            self._accounts.check_can_require_totp_for_all(request.state.admin)
        out = await self._settings.patch(body)
        details: dict[str, Any] = {}
        if body.require_totp is not None:
            details["two_factor_for_everyone"] = body.require_totp
        if turning_on:
            details["signed_out_users"] = await self._accounts.end_sessions_without_totp()
        await self._audit.record(
            request, "settings.update", fields=sorted(body.model_fields_set), **details
        )
        return out

    async def rotate(self, request: Request) -> RotateOut:
        out = await self._settings.rotate_signing_keys()
        await self._audit.record(request, "settings.rotate_keys")
        return out

    async def overview(
        self,
        range: Literal["24h", "7d", "30d"] = "24h",
        bot_id: UUID | None = None,
    ) -> OverviewOut:
        return await self._overview.overview(range, bot_id)


class RemoteAccessRoutes(RouteGroup):
    """The console on its own domain. Anyone with settings access sees it; only owners change it."""

    area = AdminArea.SETTINGS

    def __init__(
        self,
        audit: AuditRecorder,
        remote: RemoteAccessService,
        cookies: CookiePolicy,
        client_ip: ClientIp,
    ) -> None:
        super().__init__(audit)
        self._remote = remote
        self._cookies = cookies
        self._client_ip = client_ip
        r = self.router
        r.add_api_route(
            "/system/remote-access", self.get, methods=["GET"], response_model=RemoteAccessOut
        )
        r.add_api_route(
            "/system/remote-access", self.update, methods=["PUT"], response_model=RemoteAccessOut
        )
        # Only reads and tests, so viewing settings is enough.
        r.add_api_route(
            "/system/remote-access/check",
            self.check,
            methods=["POST"],
            response_model=RemoteAccessOut,
            level=AccessLevel.VIEW,
        )

    def _secure_here(self, request: Request) -> bool | None:
        """Whether this request got Secure cookies, when it came through the console route."""
        if self._client_ip.route_of(request) != "console":
            return None
        return self._cookies.is_secure(request)

    async def get(self, request: Request) -> RemoteAccessOut:
        return await self._remote.get(self._secure_here(request))

    async def check(self, request: Request) -> RemoteAccessOut:
        return await self._remote.check(self._secure_here(request))

    async def update(self, body: RemoteAccessIn, request: Request) -> RemoteAccessOut:
        out = await self._remote.update(request.state.admin, body)
        # Field names and flags only: the tunnel token never reaches the audit trail.
        await self._audit.record(
            request,
            "settings.remote_access",
            fields=sorted(body.model_fields_set),
            enabled=out.enabled,
            console_domain=out.console_domain,
            connector_replaced=bool(body.tunnel_token) and not out.token_from_environment,
            connector_removed=body.tunnel_token == "" and not out.token_from_environment,
            access_configured=bool(out.access_team_domain and out.access_aud),
        )
        return await self._remote.get(self._secure_here(request))
