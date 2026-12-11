"""Hybrid knowledge search in Postgres: pgvector + full-text, fused by rank."""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Select,
    Text,
    and_,
    cast,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from scb_core.db import Database
from scb_core.db.enums import ItemState
from scb_core.db.models import BotTopicSummary, ChunkImage, KnowledgeChunk, KnowledgeImage
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.graph import KnowledgeGraph
from scb_core.knowledge.passage_filters import (
    LowValueFilter,
    NeighbourContext,
    NoOpReranker,
    PassageSelector,
    Reranker,
    SectionJoiner,
)
from scb_core.pipeline.models import Passage, RetrievalResult

logger = logging.getLogger(__name__)


class KnowledgeRetriever:
    """Finds the best approved chunks for a question, for one bot only.

    Two ranked lists are built in one query: cosine distance on the chunk
    embeddings and full-text rank on `tsv` (terms OR-ed so a long question
    still matches). They are merged with reciprocal rank fusion, so a chunk
    found by both ranks highest. Only `approved` chunks and images are used.
    If the embedding model fails, full-text search still answers.

    The fused hits are then cleaned: link-list chunks are dropped, an optional
    reranker reorders them, near-copies are removed and MMR picks `k` that
    cover different ground. The knowledge graph may offer a few more approved
    chunks (ones naming an entity the question names, or on a page a top hit
    links to with the question's words). Each pick is then widened to its
    heading section, or else gets its neighbouring chunks (same source,
    ordinal +-1), and the graph extras are added; what is added around the
    picks shares one character budget. `Passage.via` records why each passage
    is there.

    Sections are built here, at question time, from approved chunks only (see
    `_sections`), never from text stored at ingestion: a chunk held or
    excluded later must drop out of its siblings' sections at once.
    """

    def __init__(
        self,
        database: Database,
        embedder: KnowledgeEmbedder,
        embed_model: str = KnowledgeEmbedder.MODEL_NAME,
        candidates: int = 50,
        rrf_k: int = 60,
        max_query_chars: int = 2000,
        pool_factor: int = 3,
        context_budget_chars: int = 10_000,
        section_max_chars: int = 4_000,
        section_max_chunks: int = 40,
        reranker: Reranker | None = None,
        low_value: LowValueFilter | None = None,
        selector: PassageSelector | None = None,
        graph: KnowledgeGraph | None = None,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._embed_model = embed_model
        self._candidates = candidates
        self._rrf_k = rrf_k
        self._max_query_chars = max_query_chars
        self._pool_factor = pool_factor
        self._reranker = reranker or NoOpReranker()
        self._low_value = low_value or LowValueFilter()
        self._selector = selector or PassageSelector()
        self._context = NeighbourContext(context_budget_chars, self._low_value)
        self._joiner = SectionJoiner(section_max_chars)
        self._section_max_chunks = section_max_chunks
        self._graph = graph or KnowledgeGraph()

    async def retrieve(self, bot_id: UUID, query: str, k: int = 10) -> RetrievalResult:
        query = query[: self._max_query_chars]
        if not query.strip() or k < 1:
            return RetrievalResult(embed_model=self._embed_model)
        started = time.perf_counter()
        vector: list[float] | None
        try:
            vector = await self._embedder.embed_query(query)
        except Exception as exc:  # local model trouble: fall back to text search
            logger.warning("query embedding failed: %s", type(exc).__name__)
            vector = None
        latency_ms = int((time.perf_counter() - started) * 1000)

        async with self._database.session() as session:
            ranked = (
                await session.execute(self._ranked(bot_id, query, vector, k * self._pool_factor))
            ).all()
            ids = [row.id for row in ranked]
            if not ids:
                return RetrievalResult(
                    embed_model=self._embed_model, latency_ms=latency_ms, query_embedding=vector
                )
            chunks = {
                c.id: c
                for c in await session.scalars(
                    select(KnowledgeChunk).where(KnowledgeChunk.id.in_(ids))
                )
            }
            # Fused hits are cleaned and trimmed before neighbours are fetched.
            fused = self._passages(ranked, chunks, {})
            picked = self._selector.select(
                await self._reranker.rerank(query, self._low_value.keep(fused)), k
            )
            extras = await self._graph.expand(session, bot_id, query, picked, vector)
            before, after = await self._neighbours(session, bot_id, picked, chunks)
            sections = await self._sections(session, bot_id, picked, chunks)
            links = (
                await session.execute(
                    select(ChunkImage.chunk_id, ChunkImage.image_id)
                    .join(KnowledgeImage, KnowledgeImage.id == ChunkImage.image_id)
                    .where(
                        ChunkImage.chunk_id.in_([p.id for p in [*picked, *extras]]),
                        KnowledgeImage.bot_id == bot_id,
                        KnowledgeImage.state == ItemState.APPROVED,
                    )
                    .order_by(ChunkImage.chunk_id, ChunkImage.image_id)
                )
            ).all()

        images: dict[UUID, list[UUID]] = {}
        for chunk_id, image_id in links:
            images.setdefault(chunk_id, []).append(image_id)
        passages = self._context.attach(
            [p.model_copy(update={"image_ids": images.get(p.id, [])}) for p in picked],
            before,
            after,
            sections,
            [p.model_copy(update={"image_ids": images.get(p.id, [])}) for p in extras],
        )
        return RetrievalResult(
            passages=passages,
            embed_model=self._embed_model,
            latency_ms=latency_ms,
            query_embedding=vector,
        )

    @staticmethod
    def _passages(
        ranked: Any, chunks: dict[UUID, KnowledgeChunk], images: dict[UUID, list[UUID]]
    ) -> list[Passage]:
        return [
            Passage(
                id=row.id,
                text=chunks[row.id].text,
                headings=list(chunks[row.id].headings or []),
                location=dict(chunks[row.id].location or {}),
                score=float(row.score),
                rank_vector=row.rank_vector,
                rank_text=row.rank_text,
                image_ids=images.get(row.id, []),
                embedding=KnowledgeRetriever._as_list(chunks[row.id].embedding),
            )
            for row in ranked
            if row.id in chunks
        ]

    async def _neighbours(
        self,
        session: AsyncSession,
        bot_id: UUID,
        picked: list[Passage],
        chunks: dict[UUID, KnowledgeChunk],
    ) -> tuple[dict[UUID, str], dict[UUID, str]]:
        """Text of the approved chunk before and after each pick, by pick id."""
        wanted = {
            (chunks[p.id].source_id, chunks[p.id].ordinal + step)
            for p in picked
            for step in (-1, 1)
        }
        if not picked:
            return {}, {}
        rows = await session.execute(
            select(KnowledgeChunk.source_id, KnowledgeChunk.ordinal, KnowledgeChunk.text).where(
                KnowledgeChunk.bot_id == bot_id,
                KnowledgeChunk.state == ItemState.APPROVED,
                or_(
                    *[tuple_(KnowledgeChunk.source_id, KnowledgeChunk.ordinal) == w for w in wanted]
                ),
            )
        )
        by_place = {(r.source_id, r.ordinal): r.text for r in rows}
        before: dict[UUID, str] = {}
        after: dict[UUID, str] = {}
        for p in picked:
            place = (chunks[p.id].source_id, chunks[p.id].ordinal)
            if (place[0], place[1] - 1) in by_place:
                before[p.id] = by_place[(place[0], place[1] - 1)]
            if (place[0], place[1] + 1) in by_place:
                after[p.id] = by_place[(place[0], place[1] + 1)]
        return before, after

    async def _sections(
        self,
        session: AsyncSession,
        bot_id: UUID,
        picked: list[Passage],
        chunks: dict[UUID, KnowledgeChunk],
    ) -> dict[UUID, str]:
        """Each pick's heading section, built from approved chunks only, by pick id.

        A section is every approved chunk of the same bot, source and page with
        exactly the pick's heading path, in reading order. Held and excluded
        chunks are never read, so their text cannot reach the answer model
        through a sibling. A chunk without headings has no section (it would be
        the whole document), and a section over the size limit is not used.
        """
        places: dict[UUID, tuple[UUID, tuple[str, ...], str | None]] = {}
        for p in picked:
            chunk = chunks[p.id]
            if chunk.headings:
                url = (chunk.location or {}).get("url")
                places[p.id] = (chunk.source_id, tuple(chunk.headings), self._url(url))
        if not places:
            return {}
        page = KnowledgeChunk.location["url"].astext
        wanted = [
            and_(
                KnowledgeChunk.source_id == source_id,
                KnowledgeChunk.headings == literal(list(headings), ARRAY(Text)),
                page.is_(None) if url is None else page == url,
            )
            for source_id, headings, url in set(places.values())
        ]
        numbered = (
            select(
                KnowledgeChunk.source_id,
                KnowledgeChunk.headings,
                page.label("url"),
                KnowledgeChunk.text,
                func.row_number()
                .over(
                    partition_by=(KnowledgeChunk.source_id, KnowledgeChunk.headings, page),
                    order_by=KnowledgeChunk.ordinal,
                )
                .label("n"),
            )
            .where(
                KnowledgeChunk.bot_id == bot_id,
                KnowledgeChunk.state == ItemState.APPROVED,
                or_(*wanted),
            )
            .subquery()
        )
        # One row past the cap is enough to know a section is too long to use.
        rows = await session.execute(
            select(numbered.c.source_id, numbered.c.headings, numbered.c.url, numbered.c.text)
            .where(numbered.c.n <= self._section_max_chunks + 1)
            .order_by(numbered.c.source_id, numbered.c.headings, numbered.c.url, numbered.c.n)
        )
        texts: dict[tuple[UUID, tuple[str, ...], str | None], list[str]] = {}
        for r in rows:
            texts.setdefault((r.source_id, tuple(r.headings), r.url), []).append(r.text)
        joined: dict[tuple[UUID, tuple[str, ...], str | None], str | None] = {
            place: self._joiner.join(parts) if len(parts) <= self._section_max_chunks else None
            for place, parts in texts.items()
        }
        return {
            pick_id: section
            for pick_id, place in places.items()
            if (section := joined.get(place)) is not None
        }

    @staticmethod
    def _url(value: object) -> str | None:
        return None if value is None else str(value)

    async def topic_summary(self, bot_id: UUID) -> str:
        async with self._database.session() as session:
            summary = await session.scalar(
                select(BotTopicSummary.summary).where(BotTopicSummary.bot_id == bot_id)
            )
        return summary or ""

    def _ranked(
        self, bot_id: UUID, query: str, vector: list[float] | None, k: int
    ) -> Select[Any, Any]:
        """One SQL statement: both rankings, fused, best `k` first.

        Each row also carries its place in either list (None when the chunk
        was not in that list), which the dashboard's preview shows.
        """
        visible = and_(KnowledgeChunk.bot_id == bot_id, KnowledgeChunk.state == ItemState.APPROVED)
        english: ColumnElement[Any] = literal_column("'english'::regconfig")
        # plainto_tsquery joins terms with AND; switch to OR so any term can match.
        terms = cast(
            func.replace(cast(func.plainto_tsquery(english, query), Text), "&", "|"), TSQUERY
        )
        text_rank = func.ts_rank_cd(KnowledgeChunk.tsv, terms)
        text_list = (
            select(
                KnowledgeChunk.id.label("id"),
                func.row_number().over(order_by=text_rank.desc()).label("rank"),
            )
            .where(visible, KnowledgeChunk.tsv.op("@@")(terms))
            .order_by(text_rank.desc())
            .limit(self._candidates)
            .cte("text_list")
        )
        rrf = literal(self._rrf_k)
        if vector is None:
            return (
                select(
                    text_list.c.id,
                    (literal(1.0) / (rrf + text_list.c.rank)).label("score"),
                    null().label("rank_vector"),
                    text_list.c.rank.label("rank_text"),
                )
                .order_by(text_list.c.rank)
                .limit(k)
            )
        distance = KnowledgeChunk.embedding.cosine_distance(vector)
        vector_list = (
            select(
                KnowledgeChunk.id.label("id"),
                func.row_number().over(order_by=distance).label("rank"),
            )
            .where(visible, KnowledgeChunk.embedding.is_not(None))
            .order_by(distance)
            .limit(self._candidates)
            .cte("vector_list")
        )
        score = func.coalesce(literal(1.0) / (rrf + vector_list.c.rank), 0) + func.coalesce(
            literal(1.0) / (rrf + text_list.c.rank), 0
        )
        fused_id = func.coalesce(vector_list.c.id, text_list.c.id)
        return (
            select(
                fused_id.label("id"),
                score.label("score"),
                vector_list.c.rank.label("rank_vector"),
                text_list.c.rank.label("rank_text"),
            )
            .select_from(vector_list.join(text_list, vector_list.c.id == text_list.c.id, full=True))
            .order_by(score.desc(), fused_id)
            .limit(k)
        )

    @staticmethod
    def _as_list(embedding: Any) -> list[float] | None:
        if embedding is None:
            return None
        return [float(x) for x in embedding]
