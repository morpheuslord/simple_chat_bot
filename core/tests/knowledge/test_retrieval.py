"""KnowledgeRetriever against real Postgres + pgvector (TEST_DATABASE_URL)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from pydantic_ai import Embedder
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
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.retrieval import KnowledgeRetriever
from scb_core.testing import BotFactory, HashEmbeddingModel
from sqlalchemy import update

VECTORS = HashEmbeddingModel()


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
        ordinal: int = 0,
        stored_section: str | None = None,
    ) -> UUID:
        async with self.database.session() as session:
            chunk = KnowledgeChunk(
                bot_id=bot_id,
                source_id=source_id,
                ordinal=ordinal,
                text=text,
                headings=headings or [],
                location={"page": 1},
                state=state,
                section_text=stored_section,
                embedding=VECTORS.vector(text) if embed else None,
            )
            session.add(chunk)
            await session.commit()
            return chunk.id

    async def set_state(self, chunk_id: UUID, state: ItemState) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(KnowledgeChunk).where(KnowledgeChunk.id == chunk_id).values(state=state)
            )
            await session.commit()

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
def embedding_model() -> HashEmbeddingModel:
    return HashEmbeddingModel()


@pytest.fixture
def retriever(database: Database, embedding_model: HashEmbeddingModel) -> KnowledgeRetriever:
    return KnowledgeRetriever(database, KnowledgeEmbedder(Embedder(embedding_model)))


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
    assert (top.rank_vector, top.rank_text) == (1, 1)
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
    embedding_model: HashEmbeddingModel,
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    target = await seeder.chunk(bot.id, source, "Single sign-on works with Okta and Azure AD.")
    embedding_model.fail = True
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


async def test_navigation_chunks_are_dropped_and_neighbours_attached(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    nav = "- [Managed services](../ms.html) - [Security](../sec.html) - [Cloud](../cloud.html)"
    await seeder.chunk(bot.id, source, nav, ordinal=0)
    await seeder.chunk(bot.id, source, "Intro to our managed services offer.", ordinal=1)
    hit = await seeder.chunk(
        bot.id, source, "Managed services purpose: we run your IT for you.", ordinal=2
    )
    await seeder.chunk(bot.id, source, "Managed services pricing is monthly.", ordinal=3)
    await seeder.chunk(
        bot.id, source, "Held neighbour must stay hidden.", ordinal=4, state=ItemState.HELD
    )

    result = await retriever.retrieve(bot.id, "managed services purpose", k=1)
    assert len(result.passages) == 1
    top = result.passages[0]
    assert "[Managed services](" not in top.full_text  # the menu never shows up, even as context
    assert "Held neighbour" not in top.full_text
    if top.id == hit:
        assert top.context_before == "Intro to our managed services offer."
        assert top.context_after == "Managed services pricing is monthly."


# ---------------------------------------------------------------- sections


PRICING = ["Plans", "Pricing"]
TEAM = "The Team plan costs 49 dollars per user per month."
BUSINESS = "The Business plan costs 99 dollars per user per month."
HELD = "Held sibling: internal discount code for partners."
STALE = "Stale stored section that names the internal discount code."


async def pricing_section(seeder: Seeder, bot_id: UUID, source: UUID) -> dict[str, UUID]:
    return {
        "team": await seeder.chunk(
            bot_id, source, TEAM, headings=PRICING, ordinal=1, stored_section=STALE
        ),
        "business": await seeder.chunk(bot_id, source, BUSINESS, headings=PRICING, ordinal=2),
        "held": await seeder.chunk(
            bot_id, source, HELD, headings=PRICING, ordinal=3, state=ItemState.HELD
        ),
        "enterprise": await seeder.chunk(
            bot_id, source, "Enterprise plans are priced per contract.", headings=PRICING, ordinal=4
        ),
        # A subsection and a parent heading are other sections.
        "sub": await seeder.chunk(
            bot_id, source, "Discounts for nonprofits.", headings=[*PRICING, "Nonprofit"], ordinal=5
        ),
        "parent": await seeder.chunk(
            bot_id, source, "Plans overview paragraph.", headings=["Plans"], ordinal=0
        ),
    }


async def test_section_is_built_now_from_approved_siblings_only(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await pricing_section(seeder, bot.id, source)
    result = await retriever.retrieve(bot.id, "how much does the team plan cost per user?", k=1)
    [top] = result.passages
    expected = f"{TEAM}\n{BUSINESS}\nEnterprise plans are priced per contract."
    assert top.via == "section" and top.section == expected
    assert "discount code" not in top.full_text  # neither the held sibling nor the stored copy
    assert "nonprofits" not in top.full_text and "overview" not in top.full_text


async def test_a_held_sibling_never_reaches_any_passage(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await pricing_section(seeder, bot.id, source)
    result = await retriever.retrieve(bot.id, "plan pricing discount code dollars per user")
    assert result.passages
    for passage in result.passages:
        assert HELD not in passage.full_text and STALE not in passage.full_text
        assert HELD not in passage.section


async def test_a_chunk_excluded_after_ingest_leaves_its_siblings_sections(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    ids = await pricing_section(seeder, bot.id, source)
    query = "how much does the team plan cost per user?"
    before = (await retriever.retrieve(bot.id, query, k=1)).passages[0]
    assert BUSINESS in before.section
    await seeder.set_state(ids["business"], ItemState.EXCLUDED)
    after = (await retriever.retrieve(bot.id, query, k=1)).passages[0]
    assert after.id == ids["team"]
    assert after.section == f"{TEAM}\nEnterprise plans are priced per contract."
    assert BUSINESS not in after.full_text


async def test_chunks_without_headings_get_no_section(
    retriever: KnowledgeRetriever, seeder: Seeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Our storage keeps three copies of data.", ordinal=0)
    hit = await seeder.chunk(
        bot.id, source, "Backups run nightly to a second region.", ordinal=1, stored_section=STALE
    )
    await seeder.chunk(bot.id, source, "Restores take about an hour.", ordinal=2)
    await seeder.chunk(bot.id, source, HELD, ordinal=3, state=ItemState.HELD)
    result = await retriever.retrieve(bot.id, "when do backups run nightly?", k=1)
    [top] = result.passages
    assert top.id == hit
    assert top.section == "" and top.via == "search"
    assert top.context_before == "Our storage keeps three copies of data."
    assert top.context_after == "Restores take about an hour."
    assert STALE not in top.full_text and HELD not in top.full_text


async def test_a_section_over_the_size_limit_falls_back_to_neighbours(
    database: Database, embedding_model: HashEmbeddingModel, seeder: Seeder, bot_factory: BotFactory
) -> None:
    retriever = KnowledgeRetriever(
        database, KnowledgeEmbedder(Embedder(embedding_model)), section_max_chars=60
    )
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    ids = await pricing_section(seeder, bot.id, source)
    result = await retriever.retrieve(bot.id, "how much does the team plan cost per user?", k=1)
    [top] = result.passages
    assert top.id == ids["team"]
    assert top.section == "" and top.context_after == BUSINESS
