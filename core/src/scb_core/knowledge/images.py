"""Approved knowledge images and the signed, session-bound links to them."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from scb_core.crypto import SignedTokenCodec, TokenAudience, TokenError
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind
from scb_core.db.models import KnowledgeImage, Media

logger = logging.getLogger(__name__)


class MediaClaims(BaseModel):
    """What a media signature vouches for: this image, this bot, this session."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    img: UUID
    bot: UUID
    sid: str = Field(min_length=1, max_length=128)


class ApprovedImage(BaseModel):
    id: UUID
    bot_id: UUID
    media_id: UUID
    caption: str | None
    mime: str
    bytes: int
    path: Path


class ImageLink(BaseModel):
    """What the chat reply sends to the widget for one image."""

    id: UUID
    url: str
    caption: str | None


class VerifiedImage(BaseModel):
    """A valid media request. The caller still checks the session is alive."""

    image: ApprovedImage
    session_id: str


class KnowledgeImageStore:
    """Looks up approved images and issues / checks their signed URLs.

    URLs are relative (`/v1/media/{id}?sig=...`) so the widget loads them
    from the chat origin. The signature is a MEDIA-audience token bound to
    the image, the bot and the session, and expires with the session, so
    links can't be hot-linked or reused for other images.
    """

    def __init__(
        self,
        database: Database,
        codec: SignedTokenCodec,
        media_dir: Path,
        url_prefix: str = "/v1/media",
        default_ttl: timedelta = timedelta(minutes=30),
    ) -> None:
        self._database = database
        self._codec = codec
        self._media_dir = media_dir.resolve()
        self._url_prefix = url_prefix.rstrip("/")
        self._default_ttl = default_ttl

    async def get(self, bot_id: UUID, image_id: UUID) -> ApprovedImage | None:
        found = await self._approved(bot_id, [image_id])
        return found[0] if found else None

    async def links(
        self,
        bot_id: UUID,
        session_id: str,
        image_ids: Sequence[UUID],
        ttl: timedelta | None = None,
    ) -> list[ImageLink]:
        """Signed links for the approved images among `image_ids`, in order."""
        unique = list(dict.fromkeys(image_ids))
        found = {image.id: image for image in await self._approved(bot_id, unique)}
        links = []
        for image_id in unique:
            image = found.get(image_id)
            if image is None:
                continue
            claims = MediaClaims(img=image.id, bot=bot_id, sid=session_id)
            token = await self._codec.issue(TokenAudience.MEDIA, claims, ttl or self._default_ttl)
            links.append(
                ImageLink(
                    id=image.id,
                    url=f"{self._url_prefix}/{image.id}?sig={token}",
                    caption=image.caption,
                )
            )
        return links

    async def resolve(self, image_id: UUID, signature: str) -> VerifiedImage | None:
        """Check a media request. None for a bad, expired or mismatched signature,
        or an image that is no longer approved."""
        try:
            claims = await self._codec.verify(signature, TokenAudience.MEDIA, MediaClaims)
        except TokenError:
            return None
        if claims.img != image_id:
            return None
        image = await self.get(claims.bot, image_id)
        if image is None:
            return None
        return VerifiedImage(image=image, session_id=claims.sid)

    async def _approved(self, bot_id: UUID, image_ids: Sequence[UUID]) -> list[ApprovedImage]:
        if not image_ids:
            return []
        async with self._database.session() as session:
            rows = (
                await session.execute(
                    select(KnowledgeImage, Media)
                    .join(Media, Media.id == KnowledgeImage.media_id)
                    .where(
                        KnowledgeImage.id.in_(list(image_ids)),
                        KnowledgeImage.bot_id == bot_id,
                        KnowledgeImage.state == ItemState.APPROVED,
                        Media.kind == MediaKind.KNOWLEDGE_IMAGE,
                    )
                )
            ).all()
        images = []
        for image, media in rows:
            path = self._safe_path(media.path)
            if path is None or not media.mime.startswith("image/"):
                logger.warning("knowledge image %s has an unusable media row", image.id)
                continue
            images.append(
                ApprovedImage(
                    id=image.id,
                    bot_id=image.bot_id,
                    media_id=media.id,
                    caption=image.caption,
                    mime=media.mime,
                    bytes=media.bytes,
                    path=path,
                )
            )
        return images

    def _safe_path(self, stored: str) -> Path | None:
        """The file's real location, only if it sits inside the media directory."""
        candidate = (self._media_dir / stored).resolve()
        return candidate if candidate.is_relative_to(self._media_dir) else None
