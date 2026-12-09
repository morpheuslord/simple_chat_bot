"""Admin API to worker: an upload is queued, the worker ingests it, the bot can use it."""

from __future__ import annotations

from uuid import UUID

import pytest
from pydantic_ai import Embedder
from scb_core.bots import BotView
from scb_core.db.enums import ItemState, SourceStatus
from scb_core.db.models import BotTopicSummary, KnowledgeChunk, KnowledgeSource
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.redis_store import RedisStore
from scb_worker.ingestion.ingestor import SourceIngestor
from scb_worker.ingestion.media import MediaStore
from scb_worker.ingestion.repository import KnowledgeRepository
from scb_worker.maintenance import Heartbeat
from scb_worker.processing import SourceProcessor
from scb_worker.runner import WorkerRunner
from sqlalchemy import select

from .conftest import RealHarness

GUIDE = b"# Widget guide\n\nWidgets are blue gadgets.\n\n## Setup\n\nPlug the widget in.\n"


@pytest.fixture(scope="module")
def processor() -> SourceProcessor:
    """Docling and the tokenizer load once for the module."""
    return SourceProcessor()


def worker(h: RealHarness, redis_store: RedisStore, processor: SourceProcessor) -> WorkerRunner:
    """The worker's runner on the same queue, database and media folder as the admin app."""
    ingestor = SourceIngestor(
        KnowledgeRepository(h.database),
        processor,
        KnowledgeEmbedder(Embedder(h.embedding_model)),
        MediaStore(h.settings.media_dir),
    )
    return WorkerRunner(h.queue, ingestor, Heartbeat(redis_store, h.clock))


async def work_off_the_queue(runner: WorkerRunner, h: RealHarness) -> list[UUID]:
    done = []
    while (claimed := await h.queue.claim()) is not None:
        await runner.process(claimed)
        done.append(claimed)
    return done


async def test_upload_is_ingested_by_the_worker_and_used_by_the_bot(
    admin: RealHarness, bot: BotView, redis_store: RedisStore, processor: SourceProcessor
) -> None:
    r = await admin.post(
        f"/bots/{bot.id}/sources/files",
        files=[("files", ("guide.md", GUIDE, "text/markdown"))],
    )
    assert r.status_code == 202, r.text
    source_id = UUID(r.json()["items"][0]["id"])

    runner = worker(admin, redis_store, processor)
    assert await work_off_the_queue(runner, admin) == [source_id]

    source = (await admin.get(f"/sources/{source_id}")).json()
    assert source["status"] == "ready", source
    assert source["counts"]["chunks"] > 0 and source["error"] is None
    async with admin.database.session() as s:
        chunks = list(
            await s.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id))
        )
        summary = await s.scalar(
            select(BotTopicSummary.summary).where(BotTopicSummary.bot_id == bot.id)
        )
    assert chunks and all(c.state is ItemState.APPROVED for c in chunks)
    assert summary and "Widget guide" in summary

    preview = await admin.post(
        f"/bots/{bot.id}/retrieval-preview", json={"question": "what colour are widgets?"}
    )
    assert any("blue gadgets" in p["chunk"]["text"] for p in preview.json()["passages"])

    # Excluding every chunk takes them out of the topic summary straight away.
    decision = {"items": [{"type": "chunk", "id": str(c.id)} for c in chunks], "action": "exclude"}
    assert (await admin.post(f"/bots/{bot.id}/review/decisions", json=decision)).status_code == 200
    async with admin.database.session() as s:
        after = await s.scalar(
            select(BotTopicSummary.summary).where(BotTopicSummary.bot_id == bot.id)
        )
    assert after == ""

    # Re-ingest goes through the same queue and leaves the source ready again.
    assert (await admin.post(f"/sources/{source_id}/reingest")).json()["status"] == "queued"
    assert await work_off_the_queue(runner, admin) == [source_id]
    assert (await admin.get(f"/sources/{source_id}")).json()["status"] == "ready"


async def test_the_same_source_is_queued_once_and_unknown_ids_are_404(
    admin: RealHarness, bot: BotView
) -> None:
    r = await admin.post(f"/bots/{bot.id}/sources/urls", json={"url": "https://docs.test/a"})
    source_id = r.json()["id"]
    for _ in range(3):
        assert (await admin.post(f"/sources/{source_id}/reingest")).status_code == 202
    assert (await admin.queue.stats())["pending"] == 1
    assert (
        await admin.post("/sources/00000000-0000-4000-8000-000000000000/reingest")
    ).status_code == 404


async def test_crawl_settings_are_stored_under_the_keys_the_worker_reads(
    admin: RealHarness, bot: BotView
) -> None:
    crawl = {"max_depth": 2, "max_pages": 7, "use_sitemap": True, "recrawl_every_hours": 24}
    r = await admin.post(
        f"/bots/{bot.id}/sources/urls", json={"url": "https://docs.test", "crawl": crawl}
    )
    assert r.status_code == 202, r.text
    record = await KnowledgeRepository(admin.database).load_source(UUID(r.json()["id"]))
    assert record is not None
    assert {k: record.settings[k] for k in SourceIngestor.CRAWL_KEYS} == {
        k: crawl[k] for k in SourceIngestor.CRAWL_KEYS
    }
    assert record.settings["recrawl_every_hours"] == 24
    async with admin.database.session() as s:
        row = await s.get(KnowledgeSource, UUID(r.json()["id"]))
    assert row is not None and row.status is SourceStatus.QUEUED
