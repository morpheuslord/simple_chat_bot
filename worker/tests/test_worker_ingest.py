"""Ingestion against the real test database: stages, states, atomic replacement."""

from __future__ import annotations

import uuid

import pytest
from scb_core.bots import BotConfig
from scb_core.db import Database
from scb_core.db.enums import ItemState, MediaKind, SourceKind, SourceStatus
from scb_core.db.models import (
    BotTopicSummary,
    ChunkImage,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Media,
)
from scb_core.testing import BotFactory
from scb_worker.ingestion.ingestor import IngestOutcome, SourceIngestor
from sqlalchemy import func, select
from worker_fakes import page
from worker_samples import SampleFiles

from conftest import IngestEnv

GUIDE = b"# Guide\n\nWelcome to the guide.\n\n## Setup\n\nInstall the app and sign in.\n"
SECRET_NOTE = b"# Notes\n\nPublic intro.\n\n## Ops\n\nDB_PASSWORD = hunter2hunter2 on db1.corp\n"


async def chunks_of(database: Database, source_id: uuid.UUID) -> list[KnowledgeChunk]:
    async with database.session() as session:
        rows = await session.scalars(
            select(KnowledgeChunk)
            .where(KnowledgeChunk.source_id == source_id)
            .order_by(KnowledgeChunk.ordinal)
        )
        return list(rows)


async def count(database: Database, model: type) -> int:
    async with database.session() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


class TestStagesAndStates:
    async def test_markdown_goes_through_every_stage_to_ready(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        source = await ingest_env.sources.file(bot, "guide.md", GUIDE)
        outcome = await ingest_env.ingestor.ingest(source)
        assert outcome is IngestOutcome.READY
        assert ingest_env.repository.statuses == [
            SourceStatus.CONVERTING,
            SourceStatus.CONVERTING,
            SourceStatus.SCREENING,
            SourceStatus.EMBEDDING,
        ]
        row = await ingest_env.sources.row(source)
        assert row.status is SourceStatus.READY
        assert row.error is None and row.last_ingested_at is not None
        chunks = await chunks_of(ingest_env.database, source)
        assert chunks and all(c.state is ItemState.APPROVED for c in chunks)
        assert all(c.embedding is not None and len(c.embedding) == 384 for c in chunks)
        assert any(c.headings[:1] == ["Guide"] for c in chunks)
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))
        assert all(c.bot_id == bot.id for c in chunks)

    async def test_flagged_text_is_held_and_source_needs_review(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        source = await ingest_env.sources.file(bot, "notes.md", SECRET_NOTE)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.NEEDS_REVIEW
        chunks = await chunks_of(ingest_env.database, source)
        held = [c for c in chunks if c.state is ItemState.HELD]
        assert held and any("password" in r for c in held for r in c.screen_reasons)
        assert any(c.state is ItemState.APPROVED for c in chunks)
        assert (await ingest_env.sources.row(source)).status is SourceStatus.NEEDS_REVIEW

    async def test_bot_restricted_topics_are_applied(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory(config=BotConfig(restricted_topics=["roadmap"]))
        source = await ingest_env.sources.file(bot, "a.txt", b"Our secret roadmap is here.")
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.NEEDS_REVIEW
        [chunk] = await chunks_of(ingest_env.database, source)
        assert chunk.state is ItemState.HELD and "roadmap" in chunk.screen_reasons[0]

    async def test_csv_and_xlsx(self, ingest_env: IngestEnv, bot_factory: BotFactory) -> None:
        bot = await bot_factory()
        samples = SampleFiles()
        csv = await ingest_env.sources.file(bot, "people.csv", samples.csv())
        xlsx = await ingest_env.sources.file(bot, "book.xlsx", samples.xlsx())
        assert await ingest_env.ingestor.ingest(csv) is IngestOutcome.READY
        assert await ingest_env.ingestor.ingest(xlsx) is IngestOutcome.READY
        [first, *_] = await chunks_of(ingest_env.database, xlsx)
        assert first.location["sheet"] == "Products" and first.location["row_start"] == 2

    async def test_single_url_and_crawl(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        site = ingest_env.site
        site.add("example.com", "/", page("/two", text="Welcome home page text"))
        site.add("example.com", "/two", SampleFiles().html(title="Two"))
        bot = await bot_factory()
        single = await ingest_env.sources.url(bot, "https://example.com/two")
        assert await ingest_env.ingestor.ingest(single) is IngestOutcome.READY
        crawl = await ingest_env.sources.url(
            bot,
            "https://example.com/",
            SourceKind.CRAWL,
            {"max_depth": 1, "max_pages": 5, "recrawl_every_hours": 24},
        )
        assert await ingest_env.ingestor.ingest(crawl) is IngestOutcome.READY
        urls = {c.location.get("url") for c in await chunks_of(ingest_env.database, crawl)}
        assert urls == {"https://example.com/", "https://example.com/two"}

    async def test_topic_summary_uses_approved_chunks_only(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        await ingest_env.ingestor.ingest(await ingest_env.sources.file(bot, "g.md", GUIDE))
        await ingest_env.ingestor.ingest(await ingest_env.sources.file(bot, "n.md", SECRET_NOTE))
        async with ingest_env.database.session() as session:
            summary = await session.scalar(
                select(BotTopicSummary.summary).where(BotTopicSummary.bot_id == bot.id)
            )
        assert summary and "Guide" in summary and len(summary) <= 1500
        assert "hunter2" not in summary and "db1.corp" not in summary


class TestFailures:
    @pytest.mark.parametrize(
        ("filename", "data", "message"),
        [
            ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 50, "Legacy"),
            ("a.exe", b"MZ....", "not supported"),
            ("a.pdf", b"%PDF-1.4 junk", "converted"),
            ("a.docx", b"not a zip", "valid"),
            ("empty.txt", b"   ", "No readable text"),
            ("a.csv", b"Only,Header\n", "no data rows"),
        ],
    )
    async def test_bad_files_fail_with_an_admin_readable_reason(
        self,
        ingest_env: IngestEnv,
        bot_factory: BotFactory,
        filename: str,
        data: bytes,
        message: str,
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), filename, data)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        row = await ingest_env.sources.row(source)
        assert row.status is SourceStatus.FAILED
        assert row.error and message in row.error
        assert "Traceback" not in row.error and "/" not in row.error.replace("/s", "")

    async def test_missing_upload_file(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "a.md", GUIDE)
        for path in (ingest_env.media_root / "uploads").iterdir():
            path.unlink()
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "could not be found" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    async def test_path_traversal_in_stored_path_is_refused(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        source = await ingest_env.sources.file(bot, "x.md", b"", stored_path="../../../etc/passwd")
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "not allowed" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    async def test_a_plain_settings_path_is_not_an_upload(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.url(
            await bot_factory(), "x.md", SourceKind.FILE, {"path": "uploads/x.md"}
        )
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "missing" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    @pytest.mark.parametrize("problem", ["wrong kind", "other bot", "bad id"])
    async def test_upload_media_row_must_be_this_bots_source_file(
        self, ingest_env: IngestEnv, bot_factory: BotFactory, problem: str
    ) -> None:
        bot = await bot_factory()
        if problem == "wrong kind":
            source = await ingest_env.sources.file(bot, "a.md", GUIDE, kind=MediaKind.LOGO)
        elif problem == "other bot":
            source = await ingest_env.sources.file(bot, "a.md", GUIDE, owner=await bot_factory())
        else:
            source = await ingest_env.sources.url(
                bot, "a.md", SourceKind.FILE, {"media_id": "not-a-uuid"}
            )
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "missing" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    async def test_file_source_without_any_upload(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.url(await bot_factory(), "x.md", SourceKind.FILE)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "missing" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    @pytest.mark.parametrize(
        "origin",
        [
            "http://127.0.0.1/",
            "http://localhost:8080/",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/",
            "ftp://example.com/",
            "file:///etc/passwd",
        ],
    )
    async def test_private_and_odd_urls_fail_without_fetching(
        self, ingest_env: IngestEnv, bot_factory: BotFactory, origin: str
    ) -> None:
        source = await ingest_env.sources.url(await bot_factory(), origin)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert (await ingest_env.sources.row(source)).status is SourceStatus.FAILED
        assert ingest_env.site.requests == []

    async def test_invalid_crawl_settings(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.url(
            await bot_factory(), "https://example.com/", SourceKind.CRAWL, {"max_depth": 999}
        )
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert "crawl settings" in (await ingest_env.sources.row(source)).error  # type: ignore[operator]

    async def test_unknown_source_is_skipped(self, ingest_env: IngestEnv) -> None:
        assert await ingest_env.ingestor.ingest(uuid.uuid4()) is IngestOutcome.SKIPPED
        assert ingest_env.repository.statuses == []

    async def test_unexpected_errors_are_raised_for_retry(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        ingest_env.embedder.fail = True
        with pytest.raises(RuntimeError):
            await ingest_env.ingestor.ingest(source)
        assert (await ingest_env.sources.row(source)).status is SourceStatus.EMBEDDING
        assert await chunks_of(ingest_env.database, source) == []

    async def test_fail_helper_uses_safe_default_message(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.fail(source)
        row = await ingest_env.sources.row(source)
        assert row.error == SourceIngestor.UNEXPECTED_ERROR


class TestAtomicReplacement:
    async def test_reingest_replaces_content(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        source = await ingest_env.sources.file(bot, "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        old_ids = {c.id for c in await chunks_of(ingest_env.database, source)}
        # the admin uploads a changed file and re-ingests
        upload = next((ingest_env.media_root / "uploads").iterdir())
        upload.write_bytes(b"# Prices\n\nEverything costs five dollars.\n")
        await ingest_env.ingestor.ingest(source)
        new = await chunks_of(ingest_env.database, source)
        assert new and not ({c.id for c in new} & old_ids)
        assert all("Install the app" not in c.text for c in new)
        assert any("five dollars" in c.text for c in new)

    async def test_failed_reingest_keeps_old_content(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        before = [c.id for c in await chunks_of(ingest_env.database, source)]
        ingest_env.embedder.fail = True
        with pytest.raises(RuntimeError):
            await ingest_env.ingestor.ingest(source)
        assert [c.id for c in await chunks_of(ingest_env.database, source)] == before
        # a source-level failure (file now corrupt) also leaves the old chunks alone
        ingest_env.embedder.fail = False
        next((ingest_env.media_root / "uploads").iterdir()).write_bytes(b"\x00\x01\x02" * 10)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.FAILED
        assert [c.id for c in await chunks_of(ingest_env.database, source)] == before

    async def test_other_sources_are_untouched(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        first = await ingest_env.sources.file(bot, "g.md", GUIDE)
        second = await ingest_env.sources.file(bot, "h.md", b"# Other\n\nSeparate content here.")
        await ingest_env.ingestor.ingest(first)
        await ingest_env.ingestor.ingest(second)
        keep = [c.id for c in await chunks_of(ingest_env.database, second)]
        await ingest_env.ingestor.ingest(first)
        assert [c.id for c in await chunks_of(ingest_env.database, second)] == keep

    async def test_deleting_a_source_removes_its_chunks(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        source = await ingest_env.sources.file(await bot_factory(), "g.md", GUIDE)
        await ingest_env.ingestor.ingest(source)
        async with ingest_env.database.session() as session:
            row = await session.get(KnowledgeSource, source)
            await session.delete(row)
            await session.commit()
        assert await count(ingest_env.database, KnowledgeChunk) == 0


@pytest.mark.slow
class TestImages:
    async def test_image_upload_becomes_held_image_with_files_and_links(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        png = SampleFiles().text_image(["Opening hours", "Monday to Friday"])
        source = await ingest_env.sources.file(bot, "hours.png", png)
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.NEEDS_REVIEW
        assert SourceStatus.OCR in ingest_env.repository.statuses
        async with ingest_env.database.session() as session:
            [image] = (await session.scalars(select(KnowledgeImage))).all()
            media = await session.get(Media, image.media_id)
            links = (await session.scalars(select(ChunkImage))).all()
        assert image.state is ItemState.HELD
        assert "monday" in (image.ocr_text or "").lower()
        assert media is not None and (ingest_env.media_root / media.path).read_bytes() == png
        assert media.sha256 and media.bot_id == bot.id and media.bytes == len(png)
        assert links and all(link.image_id == image.id for link in links)

    async def test_reingest_replaces_images_and_removes_files(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        samples = SampleFiles()
        source = await ingest_env.sources.file(bot, "a.png", samples.text_image(["First picture"]))
        await ingest_env.ingestor.ingest(source)
        old_files = {p for p in (ingest_env.media_root / "knowledge").rglob("*") if p.is_file()}
        next((ingest_env.media_root / "uploads").iterdir()).write_bytes(
            samples.text_image(["Second picture"])
        )
        await ingest_env.ingestor.ingest(source)
        new_files = {p for p in (ingest_env.media_root / "knowledge").rglob("*") if p.is_file()}
        assert len(new_files) == 1 and not (old_files & new_files)
        assert await count(ingest_env.database, KnowledgeImage) == 1
        # the extracted copy's media row is gone; the upload row remains
        assert await count(ingest_env.database, Media) == 2

    async def test_shared_image_file_survives_while_another_source_uses_it(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        png = SampleFiles().text_image(["Same picture"])
        one = await ingest_env.sources.file(bot, "a.png", png)
        two = await ingest_env.sources.file(bot, "b.png", png)
        await ingest_env.ingestor.ingest(one)
        await ingest_env.ingestor.ingest(two)
        files = [p for p in (ingest_env.media_root / "knowledge").rglob("*") if p.is_file()]
        assert len(files) == 1
        # replace source one's content; the shared file must stay for source two
        upload = next(
            p for p in (ingest_env.media_root / "uploads").iterdir() if p.name.endswith("a.png")
        )
        upload.write_bytes(SampleFiles().text_image(["Different now"]))
        await ingest_env.ingestor.ingest(one)
        assert files[0].exists()
        assert await count(ingest_env.database, KnowledgeImage) == 2

    async def test_docx_figure_links_to_chunks(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        bot = await bot_factory()
        source = await ingest_env.sources.file(bot, "fig.docx", SampleFiles().docx(with_image=True))
        assert await ingest_env.ingestor.ingest(source) is IngestOutcome.NEEDS_REVIEW
        assert await count(ingest_env.database, KnowledgeImage) >= 1
        assert await count(ingest_env.database, ChunkImage) >= 1

    async def test_scanned_pdf_reports_ocr_stage(
        self, ingest_env: IngestEnv, bot_factory: BotFactory
    ) -> None:
        pdf = SampleFiles().scanned_pdf(["Delivery takes three days"])
        source = await ingest_env.sources.file(await bot_factory(), "scan.pdf", pdf)
        outcome = await ingest_env.ingestor.ingest(source)
        assert outcome in {IngestOutcome.READY, IngestOutcome.NEEDS_REVIEW}
        assert ingest_env.repository.statuses[:3] == [
            SourceStatus.CONVERTING,
            SourceStatus.CONVERTING,
            SourceStatus.OCR,
        ]
        text = " ".join(c.text for c in await chunks_of(ingest_env.database, source)).lower()
        assert "delivery takes three days" in text
