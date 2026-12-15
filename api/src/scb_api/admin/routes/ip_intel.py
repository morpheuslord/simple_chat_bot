"""AbuseIPDB: its settings, and looking up who is behind an address."""

from __future__ import annotations

from fastapi import Request
from scb_core.db.enums import AdminArea

from ..schemas.ip_intel import IpIntelSettings, IpIntelSettingsUpdate, IpReputation
from ..security.audit import AuditRecorder
from ..services.ip_intel import IpIntelService
from .base import RouteGroup


class IpIntelRoutes(RouteGroup):
    """The key and look-back window are settings; a lookup only needs to see the request log."""

    area = AdminArea.SETTINGS

    def __init__(self, audit: AuditRecorder, intel: IpIntelService) -> None:
        super().__init__(audit)
        self._intel = intel
        r = self.router
        r.add_api_route(
            "/ip-intel/settings", self.get_settings, methods=["GET"], response_model=IpIntelSettings
        )
        r.add_api_route(
            "/ip-intel/settings",
            self.update_settings,
            methods=["PUT"],
            response_model=IpIntelSettings,
        )
        r.add_api_route(
            "/ip-intel/lookup",
            self.lookup,
            methods=["GET"],
            response_model=IpReputation,
            area=AdminArea.REQUESTS,
        )

    async def get_settings(self) -> IpIntelSettings:
        return await self._intel.settings()

    async def update_settings(
        self, body: IpIntelSettingsUpdate, request: Request
    ) -> IpIntelSettings:
        out = await self._intel.update(body)
        # Field names and flags only: the key never reaches the audit trail. (Detail
        # names that mention "key" are blanked by the recorder, hence these names.)
        await self._audit.record(
            request,
            "ip_intel.settings",
            fields=sorted(body.model_fields_set),
            saved_value_replaced=body.changes_key and not body.clears_key,
            saved_value_removed=body.clears_key,
            max_age_days=out.max_age_days,
            source=out.source,
        )
        return out

    async def lookup(self, ip: str, refresh: bool = False) -> IpReputation:
        return await self._intel.lookup(ip, refresh)
