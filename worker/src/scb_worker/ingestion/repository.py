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
    ChunkImage,
    KnowledgeChunk,
    KnowledgeEntity,
    KnowledgeEntityMention,
    KnowledgeImage,
    KnowledgePage,
    KnowledgePageLink,
    KnowledgeRelation,
    KnowledgeSource,
    Media,
)
from scb_core.knowledge import ConvertedSource
from scb_core.knowledge.graph import PageUrls
from scb_core.knowledge.topics import (
    KnowledgeChangeListener,
    TopicSummarizer,
    TopicSummaryStore,
)
from sqlalchemy import delete, func, insert, select, text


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


class GraphWriter:
    """Stores a source's pages, page links, entities, mentions and relations.

    Rows are inserted in bulk inside the caller's transaction. Every row carries the
    bot and the source, and mentions and relations point at the new chunk rows, so
    deleting or re-ingesting the source removes them all (ON DELETE CASCADE).
    """

    def __init__(self, session: Any, bot_id: uuid.UUID, source_id: uuid.UUID) -> None:
        self._session = session
        self._bot_id = bot_id
        self._source_id = source_id

    async def write(self, converted: ConvertedSource, chunks: dict[int, uuid.UUID]) -> None:
        pages = await self._pages(converted)
        graph = converted.graph
        owner = {"bot_id": self._bot_id, "source_id": self._source_id}
        await self._insert(
            KnowledgePageLink,
            [
                {
                    **owner,
                    "page_id": pages[link.source_url],
                    "target_key": link.target_key,
                    "anchor_text": link.text,
                }
                for link in graph.links
                if link.source_url in pages
            ],
        )
        entity_ids = {e.key: uuid.uuid4() for e in graph.entities}
        await self._insert(
            KnowledgeEntity,
            [
                {
                    **owner,
                    "id": entity_ids[e.key],
                    "page_id": pages.get(e.page_url) if e.page_url else None,
                    "name": e.name[:200],
                    "norm_name": e.norm_name[:200],
                    "type": e.type[:32],
                    "aliases": e.aliases,
                }
                for e in graph.entities
            ],
        )
        await self._insert(
            KnowledgeEntityMention,
            [
                {
                    "bot_id": self._bot_id,
                    "entity_id": entity_ids[e.key],
                    "chunk_id": chunks[ordinal],
                    "count": count,
                }
                for e in graph.entities
                for ordinal, count in e.mentions.items()
                if ordinal in chunks
            ],
        )
        await self._insert(
            KnowledgeRelation,
            [
                {
                    **owner,
                    "subject_id": entity_ids[r.subject],
                    "predicate": r.predicate[:64],
                    "object_id": entity_ids[r.object],
                    "chunk_id": chunks.get(r.chunk_ordinal)
                    if r.chunk_ordinal is not None
                    else None,
                    "method": r.method,
                    "weight": r.weight,
                }
                for r in graph.relations
                if r.subject in entity_ids and r.object in entity_ids
            ],
        )

    async def _pages(self, converted: ConvertedSource) -> dict[str, uuid.UUID]:
        """Page URL (as fetched) -> new page id."""
        ids: dict[str, uuid.UUID] = {}
        rows = []
        for page in converted.pages:
            if not page.url or page.url in ids:
                continue
            ids[page.url] = uuid.uuid4()
            rows.append(
                {
                    "id": ids[page.url],
                    "bot_id": self._bot_id,
                    "source_id": self._source_id,
                    "url": page.url,
                    "url_key": PageUrls.key(page.url),
                    "canonical": page.canonical,
                    "title": page.title,
                    "description": page.description,
                }
            )
        await self._insert(KnowledgePage, rows)
        return ids

    async def _insert(self, model: type[Any], rows: list[dict[str, Any]]) -> None:
        if rows:
            await self._session.execute(insert(model), rows)


class KnowledgeRepository:
    """Reads sources and writes ingestion results."""

    def __init__(
        self,
        database: Database,
        summarizer: TopicSummarizer | None = None,
        listener: KnowledgeChangeListener | None = None,
    ) -> None:
        self._database = database
        self._topics = TopicSummaryStore(database, summarizer, listener)

    async def load_source(self, source_id: uuid.UUID) -> SourceRecord | None:
        async with self._database.session() as session:
            source = await session.get(KnowledgeSource, source_id)
            if source is None:
                return None
            # Uploads are `source_file` media rows of the same bot, named by
            # settings.media_id; the path is relative to MEDIA_DIR.
            upload_path: str | None = None
            media_id = (source.settings or {}).get("media_id")
            if source.kind is SourceKind.FILE and media_id:
                try:
                    media = await session.get(Media, uuid.UUID(str(media_id)))
                except ValueError:
                    media = None
                if (
                    media is not None
                    and media.kind is MediaKind.SOURCE_FILE
                    and media.bot_id == source.bot_id
                ):
                    upload_path = media.path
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
        """Swap the source's old chunks, images and graph for the new ones in one transaction.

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
                        context=chunk.context,
                        section_text=chunk.section_text,
                        links=[link.model_dump() for link in chunk.links],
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
                        kind=image.kind,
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
            await session.flush()
            await GraphWriter(session, source.bot_id, source.id).write(converted, by_ordinal)
            status = SourceStatus.NEEDS_REVIEW if held else SourceStatus.READY
            row = await session.get(KnowledgeSource, source.id)
            if row is not None:
                row.status = status
                row.error = None
                row.last_ingested_at = func.now()
                row.meta = converted.source_meta()
            await session.flush()
            unused = await self._unreferenced(session, old_paths)
            await session.commit()
        return status, unused

    async def refresh_topic_summary(self, bot_id: uuid.UUID) -> str:
        """Rebuild the bot's topic summary from its approved chunks."""
        return await self._topics.refresh(bot_id)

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
        # The graph first: its rows point at the chunks (all cascade anyway, this is explicit).
        for model in (KnowledgeRelation, KnowledgeEntity, KnowledgePageLink, KnowledgePage):
            await session.execute(delete(model).where(model.source_id == source_id))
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
