"""Request log, bans, exemptions and score history."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Body, Depends, Path, Query, Request
from scb_core.db.enums import AdminArea

from ..ports import AdminRecord, BanAdminService, RequestLogService
from ..schemas.common import Page, PageParams, ReplyLabel, page_params
from ..schemas.security import (
    BanCreate,
    BanLift,
    BanOut,
    ExemptionCreate,
    ExemptionOut,
    RequestFilter,
    RequestRow,
    ScoreHistoryOut,
)
from ..security.audit import AuditRecorder
from .base import RouteGroup

Paging = Annotated[PageParams, Depends(page_params)]


class RequestLogRoutes(RouteGroup):
    area = AdminArea.REQUESTS

    def __init__(self, audit: AuditRecorder, log: RequestLogService) -> None:
        super().__init__(audit)
        self._log = log
        r = self.router
        r.add_api_route(
            "/requests", self.list_requests, methods=["GET"], response_model=Page[RequestRow]
        )
        r.add_api_route(
            "/requests/{request_id}", self.get_request, methods=["GET"], response_model=RequestRow
        )
        r.add_api_route(
            "/scores/{ip_hash}", self.scores, methods=["GET"], response_model=ScoreHistoryOut
        )

    async def list_requests(
        self,
        page: Paging,
        bot_id: UUID | None = None,
        kind: Literal["chat", "security"] | None = None,
        label: ReplyLabel | None = None,
        event: Annotated[str | None, Query(max_length=100)] = None,
        event_prefix: Annotated[str | None, Query(max_length=100)] = None,
        outcome: Annotated[str | None, Query(max_length=100)] = None,
        ip: Annotated[str | None, Query(max_length=64)] = None,
        ip_hash: Annotated[str | None, Query(max_length=128)] = None,
        session_id: Annotated[str | None, Query(max_length=128)] = None,
        country: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
        q: Annotated[str | None, Query(max_length=200)] = None,
        from_: Annotated[datetime | None, Query(alias="from")] = None,
        to: datetime | None = None,
        min_score_delta: Annotated[int | None, Query(ge=-1000, le=1000)] = None,
    ) -> Page[RequestRow]:
        flt = RequestFilter.model_validate(
            {
                "bot_id": bot_id,
                "kind": kind,
                "label": label,
                "event": event,
                "event_prefix": event_prefix,
                "outcome": outcome,
                "ip": ip,
                "ip_hash": ip_hash,
                "session_id": session_id,
                "country": country,
                "q": q,
                "from": from_,
                "to": to,
                "min_score_delta": min_score_delta,
            }
        )
        return await self._log.list(flt, page)

    async def get_request(self, request_id: int) -> RequestRow:
        return await self._log.get(request_id)

    async def scores(
        self, ip_hash: Annotated[str, Path(min_length=1, max_length=128)]
    ) -> ScoreHistoryOut:
        return await self._log.score_history(ip_hash)


class BanRoutes(RouteGroup):
    area = AdminArea.BANS

    def __init__(self, audit: AuditRecorder, bans: BanAdminService) -> None:
        super().__init__(audit)
        self._bans = bans
        r = self.router
        r.add_api_route("/bans", self.list_bans, methods=["GET"], response_model=Page[BanOut])
        r.add_api_route(
            "/bans", self.create_ban, methods=["POST"], response_model=BanOut, status_code=201
        )
        r.add_api_route(
            "/bans/permanent-review",
            self.permanent_review,
            methods=["GET"],
            response_model=Page[BanOut],
        )
        r.add_api_route("/bans/{ban_id}/lift", self.lift, methods=["POST"], response_model=BanOut)
        r.add_api_route(
            "/bans/{ban_id}/confirm-permanent",
            self.confirm,
            methods=["POST"],
            response_model=BanOut,
        )
        r.add_api_route(
            "/bans/{ban_id}/dismiss-flag", self.dismiss, methods=["POST"], response_model=BanOut
        )
        r.add_api_route(
            "/exemptions", self.list_exemptions, methods=["GET"], response_model=Page[ExemptionOut]
        )
        r.add_api_route(
            "/exemptions",
            self.add_exemption,
            methods=["POST"],
            response_model=ExemptionOut,
            status_code=201,
        )
        r.add_api_route(
            "/exemptions/{exemption_id}", self.remove_exemption, methods=["DELETE"], status_code=204
        )

    async def list_bans(
        self,
        page: Paging,
        status: Literal["active", "past", "all"] = "active",
        scope: Literal["install", "bot"] | None = None,
        bot_id: UUID | None = None,
    ) -> Page[BanOut]:
        return await self._bans.list_bans(status, scope, bot_id, page)

    async def create_ban(self, body: BanCreate, request: Request) -> BanOut:
        admin: AdminRecord = request.state.admin
        ban = await self._bans.create_manual(body, admin.id)
        await self._audit.record(request, "ban.create", ban_id=ban.id, network=ban.network)
        return ban

    async def permanent_review(self, page: Paging) -> Page[BanOut]:
        return await self._bans.permanent_review(page)

    async def lift(
        self, ban_id: UUID, request: Request, body: Annotated[BanLift | None, Body()] = None
    ) -> BanOut:
        """Lift a ban. An optional body `{"mistake": true, "note": "..."}` marks it a false
        positive; without a body this is a plain lift."""
        ban = await self._bans.lift(ban_id, body)
        await self._audit.record(
            request,
            "ban.lift",
            ban_id=ban_id,
            network=ban.network,
            mistake=bool(body and body.mistake),
        )
        return ban

    async def confirm(self, ban_id: UUID, request: Request) -> BanOut:
        admin: AdminRecord = request.state.admin
        ban = await self._bans.confirm_permanent(ban_id, admin.id)
        await self._audit.record(
            request, "ban.confirm_permanent", ban_id=ban_id, network=ban.network
        )
        return ban

    async def dismiss(self, ban_id: UUID, request: Request) -> BanOut:
        ban = await self._bans.dismiss_flag(ban_id)
        await self._audit.record(request, "ban.dismiss_flag", ban_id=ban_id)
        return ban

    async def list_exemptions(self, page: Paging) -> Page[ExemptionOut]:
        return await self._bans.list_exemptions(page)

    async def add_exemption(self, body: ExemptionCreate, request: Request) -> ExemptionOut:
        admin: AdminRecord = request.state.admin
        out = await self._bans.add_exemption(body, admin.id)
        await self._audit.record(request, "exemption.add", network=out.network)
        return out

    async def remove_exemption(self, exemption_id: UUID, request: Request) -> None:
        await self._bans.remove_exemption(exemption_id)
        await self._audit.record(request, "exemption.remove", exemption_id=exemption_id)
