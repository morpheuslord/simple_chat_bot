"""KnowledgeRetriever against real Postgres + pgvector (TEST_DATABASE_URL)."""

from __future__ import annotations

import hashlib
import math
import re
from uuid import UUID, uuid4

import pytest
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind
from scb_core.db.models import (
    BotTopicSummary,
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
)
from scb_core.knowledge.retrieval import KnowledgeRetriever
from scb_core.testing import BotFactory


class WordHashEmbedder:
    """384-dim bag-of-words vectors: shared words mean nearby vectors."""

    def __init__(self) -> None:
        self.fail = False
        self.queries: list[str] = []

    async def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        if self.fail:
            raise RuntimeError("model missing")
        return self.vector(text)

    @staticmethod
    def vector(text: str) -> list[float]:
        vec = [0.0] * 384
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            if len(word) > 2:
                vec[int(hashlib.sha256(word.encode()).hexdigest(), 16) % 384] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class Seeder:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def source(self, bot_id: UUID) -> UUID:
        async with self.database.session() as session:
            source = KnowledgeSource(bot_id=bot_id, kind=SourceKind.URL, origin="https://x.test")
            session.add(source)
            await session.commit()
            return source.id

    async def chunk(
        self,
        bot_id: UUID,
        source_id: UUID,
        text: str,
        state: ItemState = ItemState.APPROVED,
        embed: bool = True,
        headings: list[str] | None = None,
    ) -> UUID:
        async with self.database.session() as session:
            chunk = KnowledgeChunk(
                bot_id=bot_id,
                source_id=source_id,
                ordinal=0,
                text=text,
                headings=headings or [],
                location={"page": 1},
                state=state,
                embedding=WordHashEmbedder.vector(text) if embed else None,
            )
            session.add(chunk)
            await session.commit()
            return chunk.id

    async def image(self, bot_id: UUID, source_id: UUID, chunk_id: UUID, state: ItemState) -> UUID:
        async with self.database.session() as session:
            media = Media(
                bot_id=bot_id,
                kind=MediaKind.KNOWLEDGE_IMAGE,
                path=f"{uuid4()}.png",
                mime="image/png",
                bytes=10,
                sha256="0" * 64,
            )
            session.add(media)
            await session.flush()
            image = KnowledgeImage(
                bot_id=bot_id, source_id=source_id, media_id=media.id, caption="c", state=state
            )
            session.add(image)
            await session.flush()
            session.add(ChunkImage(chunk_id=chunk_id, image_id=image.id))
            await session.commit()
            return image.id


@pytest.fixture
def seeder(database: Database) -> Seeder:
    return Seeder(database)


@pytest.fixture
def embedder() -> WordHashEmbedder:
    return WordHashEmbedder()


@pytest.fixture
def retriever(database: Database, embedder: WordHashEmbedder) -> KnowledgeRetriever:
    return KnowledgeRetriever(database, embedder)


async def test_finds_the_relevant_approved_chunk_with_images(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    pricing = await seeder.chunk(
        bot.id, source, "The Team plan costs 49 dollars per user per month.", headings=["Pricing"]
    )
    await seeder.chunk(bot.id, source, "Data is encrypted at rest with AES and in transit.")
    approved = await seeder.image(bot.id, source, pricing, ItemState.APPROVED)
    await seeder.image(bot.id, source, pricing, ItemState.HELD)

    result = await retriever.retrieve(bot.id, "how much does the team plan cost per user?")
    assert result.passages[0].id == pricing
    top = result.passages[0]
    assert top.headings == ["Pricing"]
    assert top.location == {"page": 1}
    assert top.image_ids == [approved]
    assert top.embedding is not None and len(top.embedding) == 384
    assert top.score > 0
    assert result.embed_model == "BAAI/bge-small-en-v1.5"


async def test_held_excluded_and_other_bots_chunks_are_never_returned(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    other = await bot_factory()
    source = await seeder.source(bot.id)
    other_source = await seeder.source(other.id)
    text = "Internal admin console password reset procedure"
    await seeder.chunk(bot.id, source, text, state=ItemState.HELD)
    await seeder.chunk(bot.id, source, text, state=ItemState.EXCLUDED)
    await seeder.chunk(other.id, other_source, text)
    result = await retriever.retrieve(bot.id, "admin console password reset")
    assert result.passages == []


async def test_k_limits_results_and_ranks_are_ordered(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    for i in range(10):
        await seeder.chunk(bot.id, source, f"Shield feature number {i} protects endpoints.")
    result = await retriever.retrieve(bot.id, "shield feature protects endpoints", k=6)
    assert len(result.passages) == 6
    scores = [p.score for p in result.passages]
    assert scores == sorted(scores, reverse=True)


async def test_text_search_alone_works_when_embedding_fails(
    retriever: KnowledgeRetriever,
    seeder: Seeder,
    bot_factory: BotFactory,
    embedder: WordHashEmbedder,
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    target = await seeder.chunk(bot.id, source, "Single sign-on works with Okta and Azure AD.")
    embedder.fail = True
    result = await retriever.retrieve(bot.id, "does it support Okta?")
    assert [p.id for p in result.passages] == [target]


async def test_chunks_without_embeddings_are_found_by_text(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    target = await seeder.chunk(
        bot.id, source, "Backups run nightly to a second region.", embed=False
    )
    result = await retriever.retrieve(bot.id, "when do backups run")
    assert target in [p.id for p in result.passages]


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "the of and",  # stopwords only
        "'; DROP TABLE knowledge_chunks; --",
        "!!! & | ! <-> :* ()",  # tsquery operators
        "x" * 50_000,
        "كيف يتم تشفير بياناتي",
        "​‮",
        "🙂🙂",
    ],
)
async def test_absurd_and_hostile_queries_are_safe(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory, query: str
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Acme Shield product overview.")
    result = await retriever.retrieve(bot.id, query)
    assert len(result.passages) <= 6
    # The table is still there.
    assert (await retriever.retrieve(bot.id, "Acme Shield overview")).passages


async def test_zero_k_returns_nothing(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Acme Shield product overview.")
    assert (await retriever.retrieve(bot.id, "Acme", k=0)).passages == []


async def test_unknown_bot_returns_nothing(retriever: KnowledgeRetriever) -> None:
    assert (await retriever.retrieve(uuid4(), "anything at all")).passages == []


async def test_topic_summary(
    retriever: KnowledgeRetriever, bot_factory: BotFactory, database: Database
) -> None:
    bot = await bot_factory()
    assert await retriever.topic_summary(bot.id) == ""
    async with database.session() as session:
        session.add(BotTopicSummary(bot_id=bot.id, summary="Security, pricing, SSO."))
        await session.commit()
    assert await retriever.topic_summary(bot.id) == "Security, pricing, SSO."
