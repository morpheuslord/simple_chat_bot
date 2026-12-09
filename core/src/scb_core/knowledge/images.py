"""Approved knowledge images, looked up for the media endpoint and replies."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind
from scb_core.db.models import KnowledgeImage, Media

logger = logging.getLogger(__name__)


class StoredImage(BaseModel):
    """A file on the media volume that may be sent to a visitor.

    `path` is relative to the media directory, exactly as stored.
    """

    model_config = ConfigDict(frozen=True)

    path: str
    mime: str


class ApprovedImage(BaseModel):
    """An approved knowledge image of a bot, with its media file."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    bot_id: UUID
    media_id: UUID
    caption: str | None
    mime: str
    bytes: int
    path: str


class KnowledgeImageStore:
    """Looks up approved knowledge images, for one bot at a time.

    Only images in state `approved`, of media kind `knowledge_image`, with an
    image MIME type and a path that stays inside the media directory are
    returned. The gateway signs and checks the session-bound media URLs; this
    class answers "may this bot show this image, and where is the file?".
    """

    def __init__(self, database: Database, media_dir: Path) -> None:
        self._database = database
        self._media_dir = media_dir.resolve()

    async def find(self, bot: BotView, image_id: UUID) -> StoredImage | None:
        """The media endpoint's lookup (`KnowledgeImageSource`)."""
        image = await self.get(bot.id, image_id)
        return StoredImage(path=image.path, mime=image.mime) if image else None

    async def get(self, bot_id: UUID, image_id: UUID) -> ApprovedImage | None:
        found = await self.approved(bot_id, [image_id])
        return found[0] if found else None

    async def approved(self, bot_id: UUID, image_ids: Sequence[UUID]) -> list[ApprovedImage]:
        """The approved images among `image_ids`, in the order asked, no repeats."""
        wanted = list(dict.fromkeys(image_ids))
        if not wanted:
            return []
        async with self._database.session() as session:
            rows = (
                await session.execute(
                    select(KnowledgeImage, Media)
                    .join(Media, Media.id == KnowledgeImage.media_id)
                    .where(
                        KnowledgeImage.id.in_(wanted),
                        KnowledgeImage.bot_id == bot_id,
                        KnowledgeImage.state == ItemState.APPROVED,
                        Media.kind == MediaKind.KNOWLEDGE_IMAGE,
                    )
                )
            ).all()
        found: dict[UUID, ApprovedImage] = {}
        for image, media in rows:
            if not self._inside_media_dir(media.path) or not media.mime.startswith("image/"):
                logger.warning("knowledge image %s has an unusable media row", image.id)
                continue
            found[image.id] = ApprovedImage(
                id=image.id,
                bot_id=image.bot_id,
                media_id=media.id,
                caption=image.caption,
                mime=media.mime,
                bytes=media.bytes,
                path=media.path,
            )
        return [found[i] for i in wanted if i in found]

    def _inside_media_dir(self, stored: str) -> bool:
        return (self._media_dir / stored).resolve().is_relative_to(self._media_dir)
