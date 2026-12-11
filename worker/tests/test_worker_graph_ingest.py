"""The knowledge graph is stored with the source, replaced with it and deleted with it."""

from __future__ import annotations

import json
import uuid

from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import SourceKind
from scb_core.db.models import (
    KnowledgeChunk,
    KnowledgeEntity,
    KnowledgeEntityMention,
    KnowledgePage,
    KnowledgePageLink,
    KnowledgeRelation,
    KnowledgeSource,
)
from scb_core.testing import BotFactory
from scb_worker.ingestion.ingestor import IngestOutcome
from sqlalchemy import func, select

from conftest import IngestEnv

GRAPH_MODELS = (
    KnowledgePage,
    KnowledgePageLink,
    KnowledgeEntity,
    KnowledgeEntityMention,
    KnowledgeRelation,
)
ORG = {"@context": "https://schema.org", "@type": "Organization", "name": "Acme Security"}


def home(extra: str = "") -> str:
    return (
        "<html><head><title>Home | Acme</title>"
        f'<script type="application/ld+json">{json.dumps(ORG)}</script></head><body><main>'
        "<h1>Acme</h1><p>Acme Security protects small firms around the clock, every day.</p>"
        '<p>Read about <a href="/mdr">Managed detection</a> to see how alerts are handled.</p>'
        f"{extra}</main></body></html>"
    )


MDR_PAGE = (
    "<html><head><title>Managed detection | Acme</title></head><body><main>"
    "<h1>Managed detection</h1><h2>Triage</h2>"
    "<p>Analysts triage every alert within fifteen minutes and call you back.</p>"
    "</main></body></html>"
)


async def counts(database: Database) -> dict[str, int]:
    async with database.session() as session:
        return {
            model.__tablename__: int(
                await session.scalar(select(func.count()).select_from(model)) or 0
            )
            for model in GRAPH_MODELS
        }


async def crawl_source(ingest_env: IngestEnv, bot_factory: BotFactory) -> tuple[BotView, uuid.UUID]:
    ingest_env.site.add("example.com", "/", home())
    ingest_env.site.add("example.com", "/mdr", MDR_PAGE)
    bot = await bot_factory()
    source = await ingest_env.sources.url(
        bot, "https://example.com/", SourceKind.CRAWL, {"max_depth": 1, "max_pages": 5}
    )
    assert await ingest_env.ingestor.ingest(source) is IngestOutcome.READY
    return bot, source


class TestGraphStorage:
    async def test_crawl_stores_pages_links_entities_mentions_and_relations(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot, source = await crawl_source(ingest_env, bot_factory)
        async with ingest_env.database.session() as session:
            pages = {p.url: p for p in await session.scalars(select(KnowledgePage))}
            assert set(pages) == {"https://example.com/", "https://example.com/mdr"}
            assert all(p.bot_id == bot.id and p.source_id == source for p in pages.values())
            links = list(await session.scalars(select(KnowledgePageLink)))
            assert any(
                link.target_key == "https://example.com/mdr"
                and link.anchor_text == "Managed detection"
                and link.page_id == pages["https://example.com/"].id
                for link in links
            )
            entities = {
                (e.type, e.norm_name): e for e in await session.scalars(select(KnowledgeEntity))
            }
            mdr = entities[("page", "managed detection")]
            assert mdr.page_id == pages["https://example.com/mdr"].id
            assert ("organization", "acme security") in entities
            assert ("section", "triage") in entities
            mentioned = set(
                await session.scalars(
                    select(KnowledgeChunk.location["url"].astext)
                    .join(
                        KnowledgeEntityMention,
                        KnowledgeEntityMention.chunk_id == KnowledgeChunk.id,
                    )
                    .where(KnowledgeEntityMention.entity_id == mdr.id)
                )
            )
            assert mentioned == {"https://example.com/mdr"}
            triage = entities[("section", "triage")]
            part_of = await session.scalar(
                select(KnowledgeRelation).where(
                    KnowledgeRelation.subject_id == triage.id,
                    KnowledgeRelation.object_id == mdr.id,
                )
            )
            assert part_of is not None and part_of.predicate == "part_of"
            assert part_of.chunk_id is not None

    async def test_reingest_replaces_the_graph_instead_of_adding_to_it(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        _, source = await crawl_source(ingest_env, bot_factory)
        before = await counts(ingest_env.database)
        assert all(before.values()), before
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.READY
        assert await counts(ingest_env.database) == before

    async def test_deleting_the_source_removes_its_graph(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        _, source = await crawl_source(ingest_env, bot_factory)
        async with ingest_env.database.session() as session:
            await session.delete(await session.get(KnowledgeSource, source))
            await session.commit()
        assert set((await counts(ingest_env.database)).values()) == {0}
