"""Bot logos and signed knowledge images."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from scb_api.security.errors import ErrorCode, GatewayRejection
from scb_api.security.tokens import MediaClaims
from scb_core.abuse.events import ScoringEvent
from scb_core.crypto import TokenAudience, TokenExpired, TokenInvalid
from scb_core.db.enums import MediaKind
from scb_core.db.models import Media
from sqlalchemy import select

if TYPE_CHECKING:
    from scb_api.public.gateway import PublicGateway
    from scb_api.security.sessions import SessionService
    from scb_core.bots import BotRepository, BotView
    from scb_core.crypto import SignedTokenCodec
    from scb_core.db import Database


class StoredImage(BaseModel):
    """A file on the media volume that may be sent to a visitor."""

    model_config = ConfigDict(frozen=True)

    path: str
    mime: str


class KnowledgeImageSource(Protocol):
    """Finds an approved knowledge image of a bot (provided by the knowledge package)."""

    async def find(self, bot: BotView, image_id: UUID) -> StoredImage | None: ...


class MediaFiles:
    """Reads media files, never outside the media directory, only known image types."""

    IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"})
    # Even an SVG opened directly may not run scripts or load anything.
    IMAGE_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"

    def __init__(self, database: Database, media_dir: Path) -> None:
        self._database = database
        self._root = media_dir.resolve()

    async def logo(self, bot: BotView) -> StoredImage | None:
        media_id = bot.config.look.logo_media_id
        if media_id is None:
            return None
        async with self._database.session() as session:
            row = await session.scalar(
                select(Media).where(
                    Media.id == media_id,
                    Media.bot_id == bot.id,
                    Media.kind.in_([MediaKind.LOGO, MediaKind.BUBBLE_ICON]),
                )
            )
        return StoredImage(path=row.path, mime=row.mime) if row else None

    def response(self, image: StoredImage | None, cache_seconds: int) -> Response:
        if image is None or image.mime not in self.IMAGE_TYPES:
            return Response(status_code=404)
        path = (self._root / image.path).resolve()
        if not path.is_relative_to(self._root) or not path.is_file():
            return Response(status_code=404)
        return Response(
            path.read_bytes(),
            media_type=image.mime,
            headers={
                "Cache-Control": f"private, max-age={cache_seconds}",
                "Content-Security-Policy": self.IMAGE_CSP,
            },
        )


class MediaController:
    """``/media/{public_id}/logo`` and ``/v1/media/{image_id}?sig=…``.

    Every failure is an empty 404. A forged or mismatched media signature
    is scored as tampering; an expired one is not.
    """

    _PUBLIC_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

    def __init__(
        self,
        gateway: PublicGateway,
        bots: BotRepository,
        codec: SignedTokenCodec,
        sessions: SessionService,
        files: MediaFiles,
        images: KnowledgeImageSource | None = None,
    ) -> None:
        self._gateway = gateway
        self._bots = bots
        self._codec = codec
        self._sessions = sessions
        self._files = files
        self._images = images
        self.router = APIRouter()
        self.router.add_api_route("/media/{public_id}/logo", self.logo, methods=["GET"])
        self.router.add_api_route("/v1/media/{image_id}", self.image, methods=["GET"])

    async def logo(self, public_id: str) -> Response:
        if not self._PUBLIC_ID.match(public_id):
            return Response(status_code=404)
        bot = await self._bots.get_public(public_id)
        if bot is None or not bot.enabled:
            return Response(status_code=404)
        return self._files.response(await self._files.logo(bot), cache_seconds=300)

    async def image(self, image_id: str, request: Request) -> Response:
        try:
            return await self._image(image_id, request)
        except GatewayRejection as rejection:
            await self._gateway.report(request, rejection)
            return Response(status_code=404)

    async def _image(self, image_id: str, request: Request) -> Response:
        identity = self._gateway.identify(request)
        await self._gateway.admit(identity)
        signature = request.query_params.get("sig", "")
        try:
            claims = await self._codec.verify(signature, TokenAudience.MEDIA, MediaClaims)
        except TokenExpired as exc:
            raise GatewayRejection(ErrorCode.BAD_REQUEST, "media-expired") from exc
        except TokenInvalid as exc:
            raise GatewayRejection(
                ErrorCode.BAD_REQUEST, "media-signature", ScoringEvent.TAMPERING
            ) from exc
        if str(claims.image_id) != image_id:
            raise GatewayRejection(ErrorCode.BAD_REQUEST, "media-mismatch", ScoringEvent.TAMPERING)
        if not await self._sessions.exists(claims.sid):
            raise GatewayRejection(ErrorCode.BAD_REQUEST, "media-session-ended")
        bot = await self._bots.get_public(claims.bot_id)
        if bot is None or not bot.enabled or self._images is None:
            return Response(status_code=404)
        image = await self._images.find(bot, claims.image_id)
        return self._files.response(image, cache_seconds=300)
