"""Knowledge sources, chunk and image browser, and the review queue."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind, SourceStatus
from scb_core.db.models import (
    Bot,
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
)
from scb_core.knowledge.topics import TopicSummaryStore
from scb_core.pipeline import Retriever
from sqlalchemy import Select, and_, delete, func, literal, not_, select, union_all, update
from sqlalchemy.orm import defer

from ..errors import NotFound
from ..ports import IngestionQueue
from ..schemas.common import Page, PageParams
from ..schemas.knowledge import (
    ChunkOut,
    ImageOut,
    PreviewOut,
    PreviewPassage,
    ReviewDecision,
    ReviewItem,
    ReviewResult,
    SourceCounts,
    SourceOut,
    SourceSettings,
    UrlSourceCreate,
)
from ..security.uploads import ValidatedUpload
from .bots import MediaFiles
from .paging import OffsetPager

_STATES = {"approve": ItemState.APPROVED, "exclude": ItemState.EXCLUDED}


class SqlKnowledgeService:
    """Reads and reviews what the worker ingested; hands new work to the worker."""

    def __init__(
        self,
        database: Database,
        files: MediaFiles,
        queue: IngestionQueue,
        retriever: Retriever,
        topics: TopicSummaryStore,
    ) -> None:
        self._db = database
        self._files = files
        self._queue = queue
        self._retriever = retriever
        self._topics = topics

    # ---- sources ----

    async def _source_out(self, s: Any, row: KnowledgeSource) -> SourceOut:
        def count(model: Any, *where: Any) -> Select[Any]:
            return select(func.count()).select_from(model).where(model.source_id == row.id, *where)

        chunks = await s.scalar(count(KnowledgeChunk))
        held = await s.scalar(count(KnowledgeChunk, KnowledgeChunk.state == ItemState.HELD))
        excluded = await s.scalar(count(KnowledgeChunk, KnowledgeChunk.state == ItemState.EXCLUDED))
        images = await s.scalar(count(KnowledgeImage))
        held_images = await s.scalar(count(KnowledgeImage, KnowledgeImage.state == ItemState.HELD))
        stored = {k: v for k, v in row.settings.items() if k in SourceSettings.model_fields}
        return SourceOut(
            id=row.id,
            bot_id=row.bot_id,
            kind=row.kind.value,
            origin=row.origin,
            filename=row.filename,
            settings=SourceSettings(**stored),
            status=row.status.value,
            error=row.error,
            last_ingested_at=row.last_ingested_at,
            counts=SourceCounts(
                chunks=chunks or 0,
                held=(held or 0) + (held_images or 0),
                excluded=excluded or 0,
                images=images or 0,
            ),
            created_at=row.created_at,
        )

    async def list_sources(self, bot_id: UUID, page: PageParams) -> Page[SourceOut]:
        query = (
            select(KnowledgeSource)
            .options(defer(KnowledgeSource.meta))
            .where(KnowledgeSource.bot_id == bot_id)
            .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            rows = [await self._source_out(s, r) for r in await s.scalars(query)]
        return OffsetPager.build(rows, page)

    async def _require_bot(self, s: Any, bot_id: UUID) -> None:
        if await s.get(Bot, bot_id) is None:
            raise NotFound("Bot not found.")

    async def add_files(self, bot_id: UUID, files: list[ValidatedUpload]) -> list[SourceOut]:
        """Each file is stored as a `source_file` media row; the worker finds it by
        the source's `settings.media_id`, like every other stored file."""
        created: list[UUID] = []
        async with self._db.session() as s:
            await self._require_bot(s, bot_id)
            for upload in files:
                source_id, media_id = uuid4(), uuid4()
                relative = f"sources/{source_id}/original"
                await self._files.adopt(upload.path, relative)
                s.add(
                    Media(
                        id=media_id,
                        bot_id=bot_id,
                        kind=MediaKind.SOURCE_FILE,
                        path=relative,
                        mime=upload.mime,
                        bytes=upload.size,
                        sha256=upload.sha256,
                    )
                )
                s.add(
                    KnowledgeSource(
                        id=source_id,
                        bot_id=bot_id,
                        kind=SourceKind.FILE,
                        origin=f"upload:{upload.filename}",
                        filename=upload.filename,
                        settings={"media_id": str(media_id)},
                    )
                )
                created.append(source_id)
            await s.commit()
        for source_id in created:
            await self._queue.enqueue_source(source_id)
        return [await self.get_source(i) for i in created]

    async def add_url(self, bot_id: UUID, body: UrlSourceCreate) -> SourceOut:
        settings = body.crawl.model_dump() if body.crawl else {}
        source_id = uuid4()
        async with self._db.session() as s:
            await self._require_bot(s, bot_id)
            s.add(
                KnowledgeSource(
                    id=source_id,
                    bot_id=bot_id,
                    kind=SourceKind.CRAWL if body.crawl else SourceKind.URL,
                    origin=body.url,
                    settings=settings,
                )
            )
            await s.commit()
        await self._queue.enqueue_source(source_id)
        return await self.get_source(source_id)

    async def get_source(self, source_id: UUID) -> SourceOut:
        async with self._db.session() as s:
            row = await s.get(KnowledgeSource, source_id)
            if row is None:
                raise NotFound("Source not found.")
            return await self._source_out(s, row)

    async def reingest(self, source_id: UUID) -> SourceOut:
        """Back to `queued` (the queue sets it) and handed to the worker again."""
        try:
            await self._queue.enqueue_source(source_id)
        except LookupError:
            raise NotFound("Source not found.") from None
        return await self.get_source(source_id)

    async def delete_source(self, source_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(KnowledgeSource, source_id)
            if row is None:
                raise NotFound("Source not found.")
            media = list(
                await s.execute(
                    select(Media.id, Media.path)
                    .join(KnowledgeImage, KnowledgeImage.media_id == Media.id)
                    .where(KnowledgeImage.source_id == source_id)
                )
            )
            upload = self._upload_media_id(row)
            if upload is not None:
                media += list(
                    await s.execute(
                        select(Media.id, Media.path).where(
                            Media.id == upload, Media.kind == MediaKind.SOURCE_FILE
                        )
                    )
                )
            bot_id = row.bot_id
            await s.delete(row)  # chunks and images go with it (cascade)
            if media:
                await s.execute(delete(Media).where(Media.id.in_([m[0] for m in media])))
            await s.commit()
        # Its chunks are gone: rebuild the summary, which also retires cached answers.
        await self._topics.refresh(bot_id)
        await self._files.remove_tree(f"sources/{source_id}")
        for _, path in media:
            await self._files.remove_tree(path)

    @staticmethod
    def _upload_media_id(row: KnowledgeSource) -> UUID | None:
        raw = (row.settings or {}).get("media_id")
        try:
            return UUID(str(raw)) if raw else None
        except ValueError:
            return None

    # ---- chunks and images ----

    async def _chunk_out(self, s: Any, rows: list[KnowledgeChunk]) -> list[ChunkOut]:
        ids = [r.id for r in rows]
        links: dict[UUID, list[UUID]] = {}
        if ids:
            for chunk_id, image_id in await s.execute(
                select(ChunkImage.chunk_id, ChunkImage.image_id).where(ChunkImage.chunk_id.in_(ids))
            ):
                links.setdefault(chunk_id, []).append(image_id)
        return [
            ChunkOut(
                id=r.id,
                source_id=r.source_id,
                ordinal=r.ordinal,
                text=r.text,
                headings=list(r.headings),
                location=r.location,
                state=r.state.value,
                screen_reasons=list(r.screen_reasons),
                image_ids=links.get(r.id, []),
            )
            for r in rows
        ]

    @staticmethod
    def _image_out(r: KnowledgeImage) -> ImageOut:
        return ImageOut(
            id=r.id,
            source_id=r.source_id,
            url=f"/api/v1/images/{r.id}/file",
            caption=r.caption,
            ocr_text=r.ocr_text,
            location=r.location,
            state=r.state.value,
            screen_reasons=list(r.screen_reasons),
        )

    async def list_chunks(
        self,
        bot_id: UUID,
        state: str | None,
        source_id: UUID | None,
        q: str | None,
        page: PageParams,
    ) -> Page[ChunkOut]:
        C = KnowledgeChunk
        query: Select[Any] = select(C).where(C.bot_id == bot_id)
        if state:
            query = query.where(C.state == ItemState(state))
        if source_id:
            query = query.where(C.source_id == source_id)
        if q:
            query = query.where(C.text.icontains(q, autoescape=True))
        query = (
            query.order_by(C.source_id, C.ordinal)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            rows = list(await s.scalars(query))
            return OffsetPager.build(await self._chunk_out(s, rows), page)

    async def list_images(
        self, bot_id: UUID, state: str | None, source_id: UUID | None, page: PageParams
    ) -> Page[ImageOut]:
        Img = KnowledgeImage
        query: Select[Any] = select(Img).where(Img.bot_id == bot_id)
        if state:
            query = query.where(Img.state == ItemState(state))
        if source_id:
            query = query.where(Img.source_id == source_id)
        query = (
            query.order_by(Img.created_at, Img.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            rows = [self._image_out(r) for r in await s.scalars(query)]
        return OffsetPager.build(rows, page)

    async def image_file(self, image_id: UUID) -> tuple[bytes, str]:
        async with self._db.session() as s:
            media = await s.scalar(
                select(Media)
                .join(KnowledgeImage, KnowledgeImage.media_id == Media.id)
                .where(KnowledgeImage.id == image_id)
            )
        if media is None:
            raise NotFound("Image not found.")
        return await self._files.read(media.path), media.mime

    # ---- review ----

    async def review_queue(
        self, bot_id: UUID, item_type: str | None, page: PageParams
    ) -> Page[ReviewItem]:
        C, Img = KnowledgeChunk, KnowledgeImage
        parts = []
        if item_type in (None, "chunk"):
            parts.append(
                select(literal("chunk").label("t"), C.id, C.created_at).where(
                    C.bot_id == bot_id, C.state == ItemState.HELD
                )
            )
        if item_type in (None, "image"):
            parts.append(
                select(literal("image").label("t"), Img.id, Img.created_at).where(
                    Img.bot_id == bot_id, Img.state == ItemState.HELD
                )
            )
        union = union_all(*parts).subquery()
        query = (
            select(union.c.t, union.c.id)
            .order_by(union.c.created_at, union.c.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            order = [(t, i) for t, i in (await s.execute(query)).all()]
            chunk_rows = {
                r.id: r
                for r in await s.scalars(
                    select(C).where(C.id.in_([i for t, i in order if t == "chunk"]))
                )
            }
            image_rows = {
                r.id: r
                for r in await s.scalars(
                    select(Img).where(Img.id.in_([i for t, i in order if t == "image"]))
                )
            }
            chunk_out = {c.id: c for c in await self._chunk_out(s, list(chunk_rows.values()))}
        items = [
            ReviewItem(type="chunk", item=chunk_out[i])
            if t == "chunk"
            else ReviewItem(type="image", item=self._image_out(image_rows[i]))
            for t, i in order
        ]
        return OffsetPager.build(items, page)

    async def decide(self, bot_id: UUID, body: ReviewDecision) -> ReviewResult:
        state = _STATES[body.action]
        updated = 0
        missing: list[UUID] = []
        async with self._db.session() as s:
            for model, kind in ((KnowledgeChunk, "chunk"), (KnowledgeImage, "image")):
                ids = [r.id for r in body.items if r.type == kind]
                if not ids:
                    continue
                done = set(
                    await s.scalars(
                        update(model)
                        .where(model.id.in_(ids), model.bot_id == bot_id)
                        .values(state=state)
                        .returning(model.id)
                    )
                )
                updated += len(done)
                missing += [i for i in ids if i not in done]
            await self._settle_sources(s, bot_id)
            await s.commit()
        if updated:
            await self._topics.refresh(bot_id)
        return ReviewResult(updated=updated, missing=missing)

    @staticmethod
    async def _settle_sources(s: Any, bot_id: UUID) -> None:
        """A source waiting for review becomes ready once nothing of it is held."""
        C, Img, S = KnowledgeChunk, KnowledgeImage, KnowledgeSource

        def has_held(model: Any) -> Any:
            return (
                select(1)
                .where(and_(model.source_id == S.id, model.state == ItemState.HELD))
                .exists()
            )

        await s.execute(
            update(S)
            .where(
                S.bot_id == bot_id,
                S.status == SourceStatus.NEEDS_REVIEW,
                not_(has_held(C)),
                not_(has_held(Img)),
            )
            .values(status=SourceStatus.READY)
        )

    async def _set_state(self, model: Any, item_id: UUID, state: str) -> Any:
        async with self._db.session() as s:
            row = await s.get(model, item_id, with_for_update=True)
            if row is None:
                raise NotFound("Item not found.")
            row.state = ItemState(state)
            await self._settle_sources(s, row.bot_id)
            await s.commit()
            await s.refresh(row)
        await self._topics.refresh(row.bot_id)
        return row

    async def set_chunk_state(self, chunk_id: UUID, state: str) -> ChunkOut:
        row = await self._set_state(KnowledgeChunk, chunk_id, state)
        async with self._db.session() as s:
            return (await self._chunk_out(s, [row]))[0]

    async def set_image_state(self, image_id: UUID, state: str) -> ImageOut:
        return self._image_out(await self._set_state(KnowledgeImage, image_id, state))

    async def images_by_id(self, bot_id: UUID, image_ids: list[UUID]) -> list[ImageOut]:
        """This bot's images among `image_ids`, in the order asked, no repeats."""
        wanted = list(dict.fromkeys(image_ids))
        if not wanted:
            return []
        async with self._db.session() as s:
            rows = {
                r.id: r
                for r in await s.scalars(
                    select(KnowledgeImage).where(
                        KnowledgeImage.id.in_(wanted), KnowledgeImage.bot_id == bot_id
                    )
                )
            }
        return [self._image_out(rows[i]) for i in wanted if i in rows]

    async def preview(self, bot_id: UUID, question: str, top_k: int) -> PreviewOut:
        """The bot's own hybrid search (approved items only), with both ranks shown."""
        async with self._db.session() as s:
            await self._require_bot(s, bot_id)
        found = await self._retriever.retrieve(bot_id, question, top_k)
        async with self._db.session() as s:
            rows = list(
                await s.scalars(
                    select(KnowledgeChunk).where(
                        KnowledgeChunk.id.in_([p.id for p in found.passages]),
                        KnowledgeChunk.bot_id == bot_id,
                    )
                )
            )
            outs = {c.id: c for c in await self._chunk_out(s, rows)}
        image_ids = [i for p in found.passages for i in p.image_ids]
        return PreviewOut(
            passages=[
                PreviewPassage(
                    chunk=outs[p.id],
                    score=p.score,
                    rank_vector=p.rank_vector,
                    rank_text=p.rank_text,
                    via=p.via,
                    matched=p.matched,
                    section=p.section,
                    context_before=p.context_before,
                    context_after=p.context_after,
                )
                for p in found.passages
                if p.id in outs
            ],
            images=await self.images_by_id(bot_id, image_ids),
        )
