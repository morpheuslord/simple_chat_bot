"""Bots, their embed snippet and media uploads."""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, File, Form, Request, Response, UploadFile
from scb_core.db.enums import AdminArea
from scb_core.pipeline.cache import CacheStats

from ..ports import BotService
from ..schemas.bots import BotCreate, BotOut, BotPatch, EmbedOut, MediaOut
from ..schemas.common import Page, PageParams, page_params
from ..security.audit import AuditRecorder
from ..security.uploads import MEDIA_POLICY, UploadValidator
from .base import RouteGroup

Paging = Annotated[PageParams, Depends(page_params)]


class BotRoutes(RouteGroup):
    area = AdminArea.BOTS

    def __init__(self, audit: AuditRecorder, bots: BotService, uploads: UploadValidator) -> None:
        super().__init__(audit)
        self._bots = bots
        self._uploads = uploads
        r = self.router
        r.add_api_route("/bots", self.list_bots, methods=["GET"], response_model=Page[BotOut])
        r.add_api_route(
            "/bots", self.create_bot, methods=["POST"], response_model=BotOut, status_code=201
        )
        r.add_api_route("/bots/{bot_id}", self.get_bot, methods=["GET"], response_model=BotOut)
        r.add_api_route("/bots/{bot_id}", self.update_bot, methods=["PATCH"], response_model=BotOut)
        r.add_api_route(
            "/bots/{bot_id}/embed", self.embed, methods=["GET"], response_model=EmbedOut
        )
        r.add_api_route(
            "/bots/{bot_id}/media",
            self.upload_media,
            methods=["POST"],
            response_model=MediaOut,
            status_code=201,
        )
        r.add_api_route("/media/{media_id}", self.get_media, methods=["GET"])
        r.add_api_route(
            "/bots/{bot_id}/cache", self.cache_stats, methods=["GET"], response_model=CacheStats
        )
        r.add_api_route(
            "/bots/{bot_id}/cache/clear",
            self.clear_cache,
            methods=["POST"],
            response_model=CacheStats,
        )

    async def list_bots(self, page: Paging) -> Page[BotOut]:
        return await self._bots.list_bots(page)

    async def get_bot(self, bot_id: UUID) -> BotOut:
        return await self._bots.get(bot_id)

    async def create_bot(self, body: BotCreate, request: Request) -> BotOut:
        bot = await self._bots.create(body)
        await self._audit.record(request, "bot.create", bot_id=bot.id)
        return bot

    async def update_bot(self, bot_id: UUID, body: BotPatch, request: Request) -> BotOut:
        config = None
        if body.config is not None:
            # Keep an explicit `models: null`; drop sections that were not sent.
            config = body.config.model_dump(exclude_unset=True, mode="python")
        bot = await self._bots.update(
            bot_id,
            name=body.name,
            enabled=body.enabled,
            allowed_origins=body.allowed_origins,
            config=config,
        )
        changed = sorted(body.model_fields_set | {f"config.{k}" for k in (config or {})})
        await self._audit.record(request, "bot.update", bot_id=bot_id, fields=changed)
        return bot

    async def embed(self, bot_id: UUID) -> EmbedOut:
        return await self._bots.embed(bot_id)

    async def upload_media(
        self,
        bot_id: UUID,
        request: Request,
        kind: Annotated[Literal["logo", "bubble_icon"], Form()],
        file: Annotated[UploadFile, File()],
    ) -> MediaOut:
        async with self._uploads.stage(file, MEDIA_POLICY) as upload:
            media = await self._bots.save_media(bot_id, kind, upload.mime, await upload.read())
        await self._audit.record(request, "bot.media_upload", bot_id=bot_id, kind=kind)
        return media

    async def cache_stats(self, bot_id: UUID) -> CacheStats:
        return await self._bots.cache_stats(bot_id)

    async def clear_cache(self, bot_id: UUID, request: Request) -> CacheStats:
        stats = await self._bots.clear_cache(bot_id)
        await self._audit.record(request, "bot.cache_clear", bot_id=bot_id)
        return stats

    async def get_media(self, media_id: UUID) -> Response:
        data, mime = await self._bots.read_media(media_id)
        return self.image_response(data, mime)
