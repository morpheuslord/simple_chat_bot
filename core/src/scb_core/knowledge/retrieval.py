"""Hybrid knowledge search in Postgres: pgvector + full-text, fused by rank."""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import UUID

from sqlalchemy import Select, Text, and_, cast, func, literal, literal_column, null, select
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.sql.elements import ColumnElement

from scb_core.db import Database
from scb_core.db.enums import ItemState
from scb_core.db.models import BotTopicSummary, ChunkImage, KnowledgeChunk, KnowledgeImage
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.pipeline.models import Passage, RetrievalResult

logger = logging.getLogger(__name__)


class KnowledgeRetriever:
    """Finds the best approved chunks for a question, for one bot only.

    Two ranked lists are built in one query: cosine distance on the chunk
    embeddings and full-text rank on `tsv` (terms OR-ed so a long question
    still matches). They are merged with reciprocal rank fusion, so a chunk
    found by both ranks highest. Only `approved` chunks and images are used.
    If the embedding model fails, full-text search still answers.
    """

    def __init__(
        self,
        database: Database,
        embedder: KnowledgeEmbedder,
        embed_model: str = KnowledgeEmbedder.MODEL_NAME,
        candidates: int = 30,
        rrf_k: int = 60,
        max_query_chars: int = 2000,
    ) -> None:
        self._database = database
        self._embedder = embedder
        self._embed_model = embed_model
        self._candidates = candidates
        self._rrf_k = rrf_k
        self._max_query_chars = max_query_chars

    async def retrieve(self, bot_id: UUID, query: str, k: int = 6) -> RetrievalResult:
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
            ranked = (await session.execute(self._ranked(bot_id, query, vector, k))).all()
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
            links = (
                await session.execute(
                    select(ChunkImage.chunk_id, ChunkImage.image_id)
                    .join(KnowledgeImage, KnowledgeImage.id == ChunkImage.image_id)
                    .where(
                        ChunkImage.chunk_id.in_(ids),
                        KnowledgeImage.bot_id == bot_id,
                        KnowledgeImage.state == ItemState.APPROVED,
                    )
                    .order_by(ChunkImage.chunk_id, ChunkImage.image_id)
                )
            ).all()

        images: dict[UUID, list[UUID]] = {}
        for chunk_id, image_id in links:
            images.setdefault(chunk_id, []).append(image_id)
        passages = [
            Passage(
                id=row.id,
                text=chunks[row.id].text,
                headings=list(chunks[row.id].headings or []),
                location=dict(chunks[row.id].location or {}),
                score=float(row.score),
                rank_vector=row.rank_vector,
                rank_text=row.rank_text,
                image_ids=images.get(row.id, []),
                embedding=self._as_list(chunks[row.id].embedding),
            )
            for row in ranked
            if row.id in chunks
        ]
        return RetrievalResult(
            passages=passages,
            embed_model=self._embed_model,
            latency_ms=latency_ms,
            query_embedding=vector,
        )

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
