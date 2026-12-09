"""Database access for ingestion: status updates and atomic content replacement."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any, ClassVar

from pydantic import BaseModel, Field
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind, SourceStatus
from scb_core.db.models import (
    Bot,
    BotTopicSummary,
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
)
from scb_core.knowledge import ConvertedSource
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from scb_worker.ingestion.topics import TopicSummarizer


class SourceRecord(BaseModel):
    """What the worker needs to know about a source."""

    id: uuid.UUID
    bot_id: uuid.UUID
    kind: SourceKind
    origin: str
    filename: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    upload_path: str | None = None


class StoredImage(BaseModel):
    """An image file already written to MEDIA_DIR."""

    path: str
    sha256: str


class PriorReview(BaseModel):
    """Review decisions on a source's old content, so identical new content keeps them.

    Chunks are matched by the hash of their text and images by the hash of their bytes.
    When identical content appears more than once, the most cautious old state wins.
    """

    _CAUTION: ClassVar[dict[ItemState, int]] = {
        ItemState.APPROVED: 0,
        ItemState.HELD: 1,
        ItemState.EXCLUDED: 2,
    }

    chunks: dict[str, ItemState] = Field(default_factory=dict)
    images: dict[str, ItemState] = Field(default_factory=dict)

    @staticmethod
    def text_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def remember_chunk(self, text: str, state: ItemState) -> None:
        self._remember(self.chunks, self.text_hash(text), state)

    def remember_image(self, sha256: str, state: ItemState) -> None:
        self._remember(self.images, sha256, state)

    def chunk_state(self, text: str, fresh: ItemState) -> ItemState:
        return self.chunks.get(self.text_hash(text), fresh)

    def image_state(self, sha256: str, fresh: ItemState) -> ItemState:
        return self.images.get(sha256, fresh)

    @classmethod
    def _remember(cls, known: dict[str, ItemState], key: str, state: ItemState) -> None:
        if key not in known or cls._CAUTION[state] > cls._CAUTION[known[key]]:
            known[key] = state


class KnowledgeRepository:
    """Reads sources and writes ingestion results."""

    def __init__(self, database: Database, summarizer: TopicSummarizer | None = None) -> None:
        self._database = database
        self._summarizer = summarizer or TopicSummarizer()

    async def load_source(self, source_id: uuid.UUID) -> SourceRecord | None:
        async with self._database.session() as session:
            source = await session.get(KnowledgeSource, source_id)
            if source is None:
                return None
            # Uploads are found through a media row (settings.media_id) or a plain
            # relative path (settings.path) under MEDIA_DIR.
            raw_path = (source.settings or {}).get("path")
            upload_path = raw_path if isinstance(raw_path, str) else None
            media_id = (source.settings or {}).get("media_id")
            if source.kind is SourceKind.FILE and media_id:
                try:
                    media = await session.get(Media, uuid.UUID(str(media_id)))
                except ValueError:
                    media = None
                upload_path = media.path if media else upload_path
            return SourceRecord(
                id=source.id,
                bot_id=source.bot_id,
                kind=source.kind,
                origin=source.origin,
                filename=source.filename,
                settings=dict(source.settings or {}),
                upload_path=upload_path,
            )

    async def restricted_patterns(self, bot_id: uuid.UUID) -> list[str]:
        """The bot's restricted topics and patterns, used as extra screening rules."""
        async with self._database.session() as session:
            config = await session.scalar(select(Bot.config).where(Bot.id == bot_id)) or {}
        found: list[str] = []
        for key in ("restricted_topics", "restricted_patterns"):
            found += [str(v) for v in config.get(key, []) if isinstance(v, str)]
        return found

    async def set_status(
        self, source_id: uuid.UUID, status: SourceStatus, error: str | None = None
    ) -> None:
        async with self._database.session() as session:
            source = await session.get(KnowledgeSource, source_id)
            if source is not None:
                source.status = status
                source.error = error
                await session.commit()

    async def replace_content(
        self,
        source: SourceRecord,
        converted: ConvertedSource,
        embeddings: list[list[float]],
        stored_images: list[StoredImage],
    ) -> tuple[SourceStatus, list[str]]:
        """Swap the source's old chunks and images for the new ones in one transaction.

        Content identical to what was there before keeps its review state, so an
        automatic re-crawl never undoes an admin's exclude or approve decision. New
        content follows the normal rules. Returns the final status and the file paths
        that nothing references any more.
        """
        chunk_ids = [uuid.uuid4() for _ in converted.chunks]
        image_ids = [uuid.uuid4() for _ in converted.images]
        held = False
        async with self._database.session() as session:
            old_paths, prior = await self._remove_old(session, source.id)
            for chunk, chunk_id, vector in zip(
                converted.chunks, chunk_ids, embeddings, strict=True
            ):
                state = prior.chunk_state(
                    chunk.text, ItemState.HELD if chunk.flagged else ItemState.APPROVED
                )
                held = held or state is ItemState.HELD
                session.add(
                    KnowledgeChunk(
                        id=chunk_id,
                        bot_id=source.bot_id,
                        source_id=source.id,
                        ordinal=chunk.ordinal,
                        text=chunk.text,
                        headings=chunk.headings,
                        location=chunk.location.model_dump(exclude_none=True),
                        state=state,
                        screen_reasons=chunk.screen_reasons,
                        embedding=vector,
                    )
                )
            for image, image_id, stored in zip(
                converted.images, image_ids, stored_images, strict=True
            ):
                media = Media(
                    bot_id=source.bot_id,
                    kind=MediaKind.KNOWLEDGE_IMAGE,
                    path=stored.path,
                    mime=image.mime,
                    bytes=len(image.data),
                    sha256=stored.sha256,
                )
                session.add(media)
                await session.flush()
                image_state = prior.image_state(stored.sha256, ItemState.HELD)
                held = held or image_state is ItemState.HELD
                session.add(
                    KnowledgeImage(
                        id=image_id,
                        bot_id=source.bot_id,
                        source_id=source.id,
                        media_id=media.id,
                        caption=image.caption,
                        ocr_text=image.ocr_text,
                        location=image.location.model_dump(exclude_none=True),
                        state=image_state,
                        screen_reasons=image.screen_reasons,
                    )
                )
            await session.flush()
            by_ordinal = {
                c.ordinal: cid for c, cid in zip(converted.chunks, chunk_ids, strict=True)
            }
            for image, image_id in zip(converted.images, image_ids, strict=True):
                for ordinal in dict.fromkeys(image.nearby_chunk_ordinals):
                    if ordinal in by_ordinal:
                        session.add(ChunkImage(chunk_id=by_ordinal[ordinal], image_id=image_id))
            status = SourceStatus.NEEDS_REVIEW if held else SourceStatus.READY
            row = await session.get(KnowledgeSource, source.id)
            if row is not None:
                row.status = status
                row.error = None
                row.last_ingested_at = func.now()
            await session.flush()
            unused = await self._unreferenced(session, old_paths)
            await session.commit()
        return status, unused

    async def refresh_topic_summary(self, bot_id: uuid.UUID) -> str:
        """Rebuild the bot's topic summary from its approved chunks."""
        async with self._database.session() as session:
            rows = (
                await session.execute(
                    select(KnowledgeChunk.headings, KnowledgeChunk.text)
                    .where(
                        KnowledgeChunk.bot_id == bot_id,
                        KnowledgeChunk.state == ItemState.APPROVED,
                    )
                    .order_by(KnowledgeChunk.source_id, KnowledgeChunk.ordinal)
                    .limit(5000)
                )
            ).all()
            summary = self._summarizer.build((r[0] for r in rows), (r[1] for r in rows))
            statement = insert(BotTopicSummary).values(bot_id=bot_id, summary=summary)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[BotTopicSummary.bot_id],
                    set_={"summary": summary, "updated_at": func.now()},
                )
            )
            await session.commit()
        return summary

    async def _remove_old(self, session: Any, source_id: uuid.UUID) -> tuple[set[str], PriorReview]:
        """Delete the old chunks and images. Returns their file paths and review states."""
        prior = PriorReview()
        chunks = await session.execute(
            select(KnowledgeChunk.text, KnowledgeChunk.state).where(
                KnowledgeChunk.source_id == source_id
            )
        )
        for chunk_text, chunk_state in chunks.all():
            prior.remember_chunk(chunk_text, chunk_state)
        old = await session.execute(
            select(Media.id, Media.path, Media.sha256, KnowledgeImage.state)
            .join(KnowledgeImage, KnowledgeImage.media_id == Media.id)
            .where(KnowledgeImage.source_id == source_id)
        )
        rows = old.all()
        for _, _, sha256, image_state in rows:
            prior.remember_image(sha256, image_state)
        await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id))
        await session.execute(delete(KnowledgeImage).where(KnowledgeImage.source_id == source_id))
        if rows:
            await session.execute(delete(Media).where(Media.id.in_([r[0] for r in rows])))
        return {r[1] for r in rows}, prior

    @staticmethod
    async def _unreferenced(session: Any, paths: set[str]) -> list[str]:
        if not paths:
            return []
        still_used = await session.execute(
            text("SELECT DISTINCT path FROM media WHERE path = ANY(:paths)"), {"paths": list(paths)}
        )
        return sorted(paths - {row[0] for row in still_used})
