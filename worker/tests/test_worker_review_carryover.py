"""A re-ingest must not undo what an admin decided about unchanged content."""

from __future__ import annotations

import uuid

from scb_core.db import Database
from scb_core.db.enums import ItemState, SourceStatus
from scb_core.db.models import KnowledgeChunk, KnowledgeImage, KnowledgeSource
from scb_core.testing import BotFactory
from scb_worker.ingestion.repository import PriorReview
from sqlalchemy import select, update
from worker_samples import SampleFiles

from conftest import IngestEnv

GUIDE = b"# Guide\n\nWelcome to the guide.\n\n## Setup\n\nInstall the app and sign in.\n"
SECRET_NOTE = b"# Notes\n\nPublic intro.\n\n## Ops\n\nDB_PASSWORD = hunter2hunter2 on db1.corp\n"


async def chunk_states(database: Database, source_id: uuid.UUID) -> dict[str, ItemState]:
    async with database.session() as session:
        rows = await session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id)
        )
        return {c.text: c.state for c in rows}


async def set_chunk_states(database: Database, source_id: uuid.UUID, state: ItemState) -> None:
    async with database.session() as session:
        await session.execute(
            update(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id).values(state=state)
        )
        await session.commit()


async def image_states(database: Database) -> list[ItemState]:
    async with database.session() as session:
        return [i.state for i in await session.scalars(select(KnowledgeImage))]


async def source_status(database: Database, source_id: uuid.UUID) -> SourceStatus:
    async with database.session() as session:
        row = await session.get(KnowledgeSource, source_id)
        assert row is not None
        return row.status


class TestChunkDecisionsSurvive:
    async def test_excluded_chunks_stay_excluded(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        await set_chunk_states(ingest_env.database, source, ItemState.EXCLUDED)
        await ingest_env.ingestor.ingest(source)
        states = await chunk_states(ingest_env.database, source)
        assert states and set(states.values()) == {ItemState.EXCLUDED}

    async def test_admin_approved_flagged_chunk_stays_approved(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "n.md", SECRET_NOTE)
        await ingest_env.ingestor.ingest(source)
        assert ItemState.HELD in (await chunk_states(ingest_env.database, source)).values()
        await set_chunk_states(ingest_env.database, source, ItemState.APPROVED)
        await ingest_env.ingestor.ingest(source)
        states = await chunk_states(ingest_env.database, source)
        assert set(states.values()) == {ItemState.APPROVED}
        assert await source_status(ingest_env.database, source) is SourceStatus.READY

    async def test_held_chunks_stay_held_and_source_needs_review(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "n.md", SECRET_NOTE)
        await ingest_env.ingestor.ingest(source)
        before = await chunk_states(ingest_env.database, source)
        await ingest_env.ingestor.ingest(source)
        assert await chunk_states(ingest_env.database, source) == before
        assert await source_status(ingest_env.database, source) is SourceStatus.NEEDS_REVIEW

    async def test_changed_content_follows_the_normal_rules(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        await set_chunk_states(ingest_env.database, source, ItemState.EXCLUDED)
        next((ingest_env.media_root / "uploads").iterdir()).write_bytes(
            b"# Prices\n\nEverything costs five dollars.\n"
        )
        await ingest_env.ingestor.ingest(source)
        states = await chunk_states(ingest_env.database, source)
        assert any("five dollars" in text for text in states)
        assert set(states.values()) == {ItemState.APPROVED}

    async def test_new_flagged_content_is_held_even_if_old_text_was_approved(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        next((ingest_env.media_root / "uploads").iterdir()).write_bytes(SECRET_NOTE)
        await ingest_env.ingestor.ingest(source)
        assert ItemState.HELD in (await chunk_states(ingest_env.database, source)).values()


class TestImageDecisionsSurvive:
    async def test_approved_image_stays_approved(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        png = SampleFiles().text_image(["Opening hours"])
        source = await ingest_env.sources.file(await bot_factory(), "a.png", png)
        await ingest_env.ingestor.ingest(source)
        assert await image_states(ingest_env.database) == [ItemState.HELD]
        async with ingest_env.database.session() as session:
            await session.execute(update(KnowledgeImage).values(state=ItemState.APPROVED))
            await session.commit()
        await ingest_env.ingestor.ingest(source)
        assert await image_states(ingest_env.database) == [ItemState.APPROVED]

    async def test_excluded_image_stays_excluded(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        png = SampleFiles().text_image(["Opening hours"])
        source = await ingest_env.sources.file(await bot_factory(), "a.png", png)
        await ingest_env.ingestor.ingest(source)
        async with ingest_env.database.session() as session:
            await session.execute(update(KnowledgeImage).values(state=ItemState.EXCLUDED))
            await session.commit()
        await ingest_env.ingestor.ingest(source)
        assert await image_states(ingest_env.database) == [ItemState.EXCLUDED]

    async def test_a_different_image_is_held_again(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        samples = SampleFiles()
        source = await ingest_env.sources.file(
            await bot_factory(), "a.png", samples.text_image(["First picture"])
        )
        await ingest_env.ingestor.ingest(source)
        async with ingest_env.database.session() as session:
            await session.execute(update(KnowledgeImage).values(state=ItemState.APPROVED))
            await session.commit()
        next((ingest_env.media_root / "uploads").iterdir()).write_bytes(
            samples.text_image(["Second picture"])
        )
        await ingest_env.ingestor.ingest(source)
        assert await image_states(ingest_env.database) == [ItemState.HELD]


class TestPriorReview:
    def test_unknown_content_gets_the_fresh_state(self) -> None:
        prior = PriorReview()
        assert prior.chunk_state("never seen", ItemState.APPROVED) is ItemState.APPROVED
        assert prior.image_state("0" * 64, ItemState.HELD) is ItemState.HELD

    def test_duplicates_keep_the_most_cautious_state(self) -> None:
        prior = PriorReview()
        for state in (ItemState.APPROVED, ItemState.EXCLUDED, ItemState.HELD):
            prior.remember_chunk("same", state)
        assert prior.chunk_state("same", ItemState.APPROVED) is ItemState.EXCLUDED

    def test_empty_and_unicode_text_hash_fine(self) -> None:
        prior = PriorReview()
        prior.remember_chunk("", ItemState.EXCLUDED)
        prior.remember_chunk("naïve 日本語 \U0001f600", ItemState.HELD)
        assert prior.chunk_state("", ItemState.APPROVED) is ItemState.EXCLUDED
        assert prior.chunk_state("naïve 日本語 \U0001f600", ItemState.APPROVED) is ItemState.HELD
