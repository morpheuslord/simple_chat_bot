"""Graph and section expansion in KnowledgeRetriever, against real Postgres (pg_trgm)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from pydantic_ai import Embedder
from scb_core.db import Database
from scb_core.db.enums import ItemState, RelationMethod, SourceKind
from scb_core.db.models import (
    KnowledgeChunk,
    KnowledgeEntity,
    KnowledgeEntityMention,
    KnowledgePage,
    KnowledgePageLink,
    KnowledgeRelation,
    KnowledgeSource,
)
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.graph import EntityNames, GraphSettings, KnowledgeGraph, PageUrls
from scb_core.knowledge.retrieval import KnowledgeRetriever
from scb_core.testing import BotFactory, HashEmbeddingModel

VECTORS = HashEmbeddingModel()
NAMES = EntityNames()
HOME = "https://acme.test/"
MDR = "https://acme.test/mdr"


class GraphSeeder:
    def __init__(self, database: Database) -> None:
        self.database = database

    async def add(self, row: Any) -> UUID:
        async with self.database.session() as session:
            session.add(row)
            await session.commit()
            row_id: UUID = row.id
            return row_id

    async def source(self, bot_id: UUID) -> UUID:
        return await self.add(KnowledgeSource(bot_id=bot_id, kind=SourceKind.CRAWL, origin=HOME))

    async def chunk(
        self,
        bot_id: UUID,
        source_id: UUID,
        text: str,
        url: str | None = None,
        ordinal: int = 0,
        embed: bool = True,
        state: ItemState = ItemState.APPROVED,
        section: str | None = None,
        headings: list[str] | None = None,
    ) -> UUID:
        return await self.add(
            KnowledgeChunk(
                bot_id=bot_id,
                source_id=source_id,
                ordinal=ordinal,
                text=text,
                headings=headings or [],
                location={"url": url} if url else {},
                state=state,
                section_text=section,
                embedding=VECTORS.vector(text) if embed else None,
            )
        )

    async def page(self, bot_id: UUID, source_id: UUID, url: str) -> UUID:
        return await self.add(
            KnowledgePage(bot_id=bot_id, source_id=source_id, url=url, url_key=PageUrls.key(url))
        )

    async def link(self, bot_id: UUID, source_id: UUID, page: UUID, target: str, text: str) -> None:
        await self.add(
            KnowledgePageLink(
                bot_id=bot_id,
                source_id=source_id,
                page_id=page,
                target_key=PageUrls.key(target),
                anchor_text=text,
            )
        )

    async def entity(
        self,
        bot_id: UUID,
        source_id: UUID,
        name: str,
        mentions: list[UUID] | None = None,
        aliases: list[str] | None = None,
        type_: str = "term",
    ) -> UUID:
        entity_id = await self.add(
            KnowledgeEntity(
                bot_id=bot_id,
                source_id=source_id,
                name=name,
                norm_name=NAMES.normalise(name),
                type=type_,
                aliases=[NAMES.normalise(a) for a in aliases or []],
            )
        )
        async with self.database.session() as session:
            for chunk_id in mentions or []:
                session.add(
                    KnowledgeEntityMention(entity_id=entity_id, chunk_id=chunk_id, bot_id=bot_id)
                )
            await session.commit()
        return entity_id

    async def relation(
        self,
        bot_id: UUID,
        source_id: UUID,
        subject: UUID,
        obj: UUID,
        chunk_id: UUID | None,
        method: RelationMethod = RelationMethod.HEADING,
    ) -> None:
        await self.add(
            KnowledgeRelation(
                bot_id=bot_id,
                source_id=source_id,
                subject_id=subject,
                predicate="part_of",
                object_id=obj,
                chunk_id=chunk_id,
                method=method,
            )
        )


@pytest.fixture
def seeder(database: Database) -> GraphSeeder:
    return GraphSeeder(database)


@pytest.fixture
def retriever(database: Database) -> KnowledgeRetriever:
    return KnowledgeRetriever(database, KnowledgeEmbedder(Embedder(HashEmbeddingModel())))


async def test_chunks_naming_a_matched_entity_are_added_approved_and_bot_only(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot, other = await bot_factory(), await bot_factory()
    source, other_source = await seeder.source(bot.id), await seeder.source(other.id)
    hit = await seeder.chunk(bot.id, source, "Acme Shield protects every laptop you own.")
    install = await seeder.chunk(
        bot.id, source, "Installation takes ten minutes per device, no reboot.", embed=False
    )
    held = await seeder.chunk(
        bot.id, source, "Held text that must stay hidden.", embed=False, state=ItemState.HELD
    )
    foreign = await seeder.chunk(
        other.id, other_source, "Another bot's install notes.", embed=False
    )
    await seeder.entity(bot.id, source, "Acme Shield", [hit, install, held])
    await seeder.entity(other.id, other_source, "Acme Shield", [foreign])

    result = await retriever.retrieve(bot.id, "What is Acme Shield?")
    by_id = {p.id: p for p in result.passages}
    assert by_id[hit].via == "search"
    assert by_id[install].via == "entity" and by_id[install].matched == ["Acme Shield"]
    assert by_id[install].rank_vector is None and by_id[install].rank_text is None
    assert held not in by_id and foreign not in by_id
    assert [p.id for p in result.passages][-1] == install  # extras come last


async def test_aliases_and_fuzzy_names_match(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "We protect small firms around the clock.")
    by_alias = await seeder.chunk(
        bot.id, source, "Our analysts answer within minutes.", embed=False
    )
    # No word shared with the question, so only the entity can bring it in.
    by_fuzzy = await seeder.chunk(
        bot.id, source, "Snapshots are copied nightly to two regions.", embed=False
    )
    await seeder.entity(
        bot.id, source, "Managed Security Service Provider", [by_alias], aliases=["MSSP"]
    )
    await seeder.entity(bot.id, source, "Cloud Backup Service", [by_fuzzy])

    alias = await retriever.retrieve(bot.id, "are you an MSSP?")
    assert by_alias in {p.id for p in alias.passages if p.via == "entity"}
    fuzzy = await retriever.retrieve(bot.id, "tell me about the cloud backup services")
    assert by_fuzzy in {p.id for p in fuzzy.passages if p.via == "entity"}


async def test_heading_relations_bring_child_sections(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Managed security keeps attackers out of your network.")
    detection = await seeder.chunk(
        bot.id, source, "Alerts are triaged by people, not scripts.", embed=False
    )
    parent = await seeder.entity(bot.id, source, "Managed security", type_="section")
    child = await seeder.entity(bot.id, source, "Detection", type_="section")
    await seeder.relation(bot.id, source, child, parent, detection)

    result = await retriever.retrieve(bot.id, "what is in managed security?")
    assert detection in {p.id for p in result.passages if p.via == "entity"}


async def test_pages_linked_from_top_hits_with_the_questions_words_are_added(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Managed detection is our core service.", url=HOME)
    linked = await seeder.chunk(
        bot.id, source, "Analysts triage alerts within fifteen minutes.", url=MDR, embed=False
    )
    unrelated = await seeder.chunk(
        bot.id, source, "We are hiring analysts in three cities.", url=HOME + "jobs", embed=False
    )
    home = await seeder.page(bot.id, source, HOME)
    await seeder.page(bot.id, source, MDR)
    await seeder.page(bot.id, source, HOME + "jobs")
    await seeder.link(bot.id, source, home, MDR + "/", "Managed detection")
    await seeder.link(bot.id, source, home, HOME + "jobs", "Careers")

    result = await retriever.retrieve(bot.id, "how does managed detection work?")
    by_id = {p.id: p for p in result.passages}
    assert by_id[linked].via == "link" and by_id[linked].matched == ["Managed detection"]
    assert unrelated not in by_id


async def test_the_section_is_given_instead_of_neighbours_same_page_only(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    pricing = HOME + "pricing"
    team, business = "The Team plan costs 49 dollars.", "The Business plan costs 99 dollars."
    # The stored copy is stale and carries held text: it must never be read.
    stale = f"{team}\nHeld sibling: partner discount code."
    await seeder.chunk(bot.id, source, "Neighbour text before the pricing hit.", pricing, 0)
    hit = await seeder.chunk(bot.id, source, team, pricing, 1, section=stale, headings=["Pricing"])
    await seeder.chunk(bot.id, source, business, pricing, 2, headings=["Pricing"])
    await seeder.chunk(
        bot.id,
        source,
        "Held sibling: partner discount code.",
        pricing,
        3,
        state=ItemState.HELD,
        headings=["Pricing"],
    )
    # The same heading on another page of the same crawl is another section.
    await seeder.chunk(
        bot.id, source, "Jobs page pricing notes.", HOME + "jobs", 4, headings=["Pricing"]
    )
    result = await retriever.retrieve(bot.id, "how much is the team plan?", k=1)
    [top] = result.passages
    assert top.id == hit
    assert top.via == "section" and top.section == f"{team}\n{business}"
    assert top.context_before == "" and top.full_text == top.section
    assert "discount code" not in top.full_text and "Jobs page" not in top.full_text


async def test_without_graph_rows_results_are_plain_search(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    for i in range(3):
        await seeder.chunk(bot.id, source, f"Plain passage number {i} about backups.", ordinal=i)
    result = await retriever.retrieve(bot.id, "backups")
    assert result.passages and all(p.via == "search" for p in result.passages)


async def test_graph_can_be_switched_off_and_hostile_queries_are_safe(
    database: Database, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    await seeder.chunk(bot.id, source, "Acme Shield protects every laptop.")
    extra = await seeder.chunk(bot.id, source, "Install notes for devices.", embed=False)
    await seeder.entity(bot.id, source, "Acme Shield", [extra])
    off = KnowledgeRetriever(
        database,
        KnowledgeEmbedder(Embedder(HashEmbeddingModel())),
        graph=KnowledgeGraph(settings=GraphSettings(enabled=False)),
    )
    assert all(p.via == "search" for p in (await off.retrieve(bot.id, "Acme Shield")).passages)
    on = KnowledgeRetriever(database, KnowledgeEmbedder(Embedder(HashEmbeddingModel())))
    for query in ("'; DROP TABLE knowledge_entities; --", "%%%", "\\x00", "a" * 3000, "Ω≈ç√"):
        await on.retrieve(bot.id, query)


async def test_graph_extras_never_bring_a_section_or_held_siblings(
    retriever: KnowledgeRetriever, seeder: GraphSeeder, bot_factory: BotFactory
) -> None:
    bot = await bot_factory()
    source = await seeder.source(bot.id)
    hit = await seeder.chunk(bot.id, source, "Acme Shield protects every laptop you own.", MDR, 10)
    install = await seeder.chunk(
        bot.id,
        source,
        "Installation takes ten minutes per device, no reboot.",
        MDR,
        1,
        embed=False,
        section="Stale copy with the held install secret.",
        headings=["Install"],
    )
    await seeder.chunk(
        bot.id,
        source,
        "Held install secret: the admin bypass code.",
        MDR,
        2,
        embed=False,
        state=ItemState.HELD,
        headings=["Install"],
    )
    await seeder.chunk(
        bot.id,
        source,
        "Install on Linux with one command.",
        MDR,
        3,
        embed=False,
        headings=["Install"],
    )
    await seeder.entity(bot.id, source, "Acme Shield", [hit, install])
    result = await retriever.retrieve(bot.id, "What is Acme Shield?")
    by_id = {p.id: p for p in result.passages}
    extra = by_id[install]
    assert extra.via == "entity"
    assert extra.section == "" and extra.context_before == "" and extra.context_after == ""
    for passage in result.passages:
        assert "secret" not in passage.full_text
