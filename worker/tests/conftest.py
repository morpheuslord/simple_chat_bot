"""Shared fixtures for worker tests that use the real test database."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from scb_core.bots import BotView
from scb_core.db import Database
from scb_core.db.enums import MediaKind, SourceKind, SourceStatus
from scb_core.db.models import KnowledgeSource, Media
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.jobs import IngestionQueue
from scb_core.redis_store import RedisStore
from scb_worker.ingestion.ingestor import SourceIngestor
from scb_worker.ingestion.media import MediaStore
from scb_worker.ingestion.repository import KnowledgeRepository
from scb_worker.processing import SourceProcessor
from worker_fakes import FakeResolver, Site


class FakeEmbedder(KnowledgeEmbedder):
    """Deterministic 384-dim vectors, no model needed."""

    def __init__(self) -> None:
        self.fail = False
        self.calls = 0

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("embedder exploded")
        return [self._vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    def _vector(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode()).digest()
        return [seed[i % 32] / 255 + 0.001 for i in range(self.DIMENSIONS)]


class RecordingRepository(KnowledgeRepository):
    """Remembers every status the ingestor sets, in order."""

    def __init__(self, database: Database) -> None:
        super().__init__(database)
        self.statuses: list[SourceStatus] = []

    async def set_status(
        self, source_id: uuid.UUID, status: SourceStatus, error: str | None = None
    ) -> None:
        self.statuses.append(status)
        await super().set_status(source_id, status, error)


class SourceFactory:
    """Creates sources and the upload files behind them."""

    def __init__(self, database: Database, media_root: Path) -> None:
        self._database = database
        self._root = media_root

    async def file(
        self,
        bot: BotView,
        filename: str,
        data: bytes,
        settings: dict[str, Any] | None = None,
        *,
        stored_path: str | None = None,
        kind: MediaKind = MediaKind.SOURCE_FILE,
        owner: BotView | None = None,
    ) -> uuid.UUID:
        """An uploaded file as the admin API stores it: a `source_file` media row.

        `stored_path` records a path without writing anything; `kind` and
        `owner` let a test break the media row on purpose.
        """
        relative = stored_path or f"uploads/{uuid.uuid4().hex}-{filename}"
        if stored_path is None:
            path = self._root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        async with self._database.session() as session:
            media = Media(
                bot_id=(owner or bot).id,
                kind=kind,
                path=relative,
                mime="application/octet-stream",
                bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
            session.add(media)
            await session.flush()
            source = KnowledgeSource(
                bot_id=bot.id,
                kind=SourceKind.FILE,
                origin=filename,
                filename=filename,
                settings={"media_id": str(media.id), **(settings or {})},
                status=SourceStatus.QUEUED,
            )
            session.add(source)
            await session.commit()
            return source.id

    async def url(
        self,
        bot: BotView,
        origin: str,
        kind: SourceKind = SourceKind.URL,
        settings: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        async with self._database.session() as session:
            source = KnowledgeSource(
                bot_id=bot.id,
                kind=kind,
                origin=origin,
                settings=settings or {},
                status=SourceStatus.QUEUED,
            )
            session.add(source)
            await session.commit()
            return source.id

    async def row(self, source_id: uuid.UUID) -> KnowledgeSource:
        async with self._database.session() as session:
            source = await session.get(KnowledgeSource, source_id)
            assert source is not None
            return source


class IngestEnv:
    """A fully wired ingestor over the test database, a temp media dir and a fake embedder."""

    def __init__(
        self, database: Database, media_root: Path, site: Site, processor: SourceProcessor
    ) -> None:
        self.database = database
        self.media_root = media_root
        self.embedder = FakeEmbedder()
        self.repository = RecordingRepository(database)
        self.media = MediaStore(media_root)
        self.site = site
        self.ingestor = SourceIngestor(self.repository, processor, self.embedder, self.media)
        self.sources = SourceFactory(database, media_root)


@pytest.fixture(scope="session")
def shared_processor() -> SourceProcessor:
    """One processor for the session so Docling and the tokenizer load once."""
    return SourceProcessor()


@pytest.fixture
def ingest_env(database: Database, tmp_path: Path, shared_processor: SourceProcessor) -> IngestEnv:
    site = Site()
    site.add("example.com", "/robots.txt", "", "text/plain", status=404)
    processor = SourceProcessor(
        converter=shared_processor._converter,
        tabular=shared_processor._tabular,
        chunker=shared_processor._chunker,
        images=shared_processor._images,
        crawler=site.crawler(FakeResolver()),
    )
    return IngestEnv(database, tmp_path / "media", site, processor)


@pytest.fixture
def ingest_queue(redis_store: RedisStore, database: Database) -> IngestionQueue:
    return IngestionQueue(redis_store, database)
