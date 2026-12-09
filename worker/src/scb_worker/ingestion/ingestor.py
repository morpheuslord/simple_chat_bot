"""Runs one knowledge source through every ingestion stage."""

from __future__ import annotations

import asyncio
import logging
import uuid
from enum import StrEnum
from typing import ClassVar

from pydantic import ValidationError
from scb_core.db.enums import SourceKind, SourceStatus
from scb_core.knowledge import ConvertedSource
from scb_core.knowledge.embedding import KnowledgeEmbedder

from scb_worker.ingestion.media import MediaStore
from scb_worker.ingestion.repository import KnowledgeRepository, SourceRecord, StoredImage
from scb_worker.processing import CrawlSettings, SourceProcessor
from scb_worker.processing.errors import CorruptSourceError, SourceError

log = logging.getLogger(__name__)


class IngestOutcome(StrEnum):
    READY = "ready"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    SKIPPED = "skipped"


class SourceIngestor:
    """Loads a source, processes it, embeds it and stores the result.

    Problems with the source itself (bad file, blocked URL, ...) end as a
    `failed` status with a message an admin can read. Anything unexpected is
    raised so the caller can retry; the old content stays in place either way.
    """

    STAGES: ClassVar[dict[str, SourceStatus]] = {
        "converting": SourceStatus.CONVERTING,
        "ocr": SourceStatus.OCR,
        "screening": SourceStatus.SCREENING,
    }
    CRAWL_KEYS: ClassVar[tuple[str, ...]] = ("max_depth", "max_pages", "use_sitemap")
    UNEXPECTED_ERROR: ClassVar[str] = "Ingestion failed unexpectedly. Try again in a moment."
    TIMEOUT_ERROR: ClassVar[str] = "Ingestion took too long and was stopped."

    def __init__(
        self,
        repository: KnowledgeRepository,
        processor: SourceProcessor,
        embedder: KnowledgeEmbedder,
        media: MediaStore,
    ) -> None:
        self._repository = repository
        self._processor = processor
        self._embedder = embedder
        self._media = media

    async def ingest(self, source_id: uuid.UUID) -> IngestOutcome:
        source = await self._repository.load_source(source_id)
        if source is None:
            return IngestOutcome.SKIPPED
        try:
            return await self._run(source)
        except SourceError as exc:
            await self._repository.set_status(source.id, SourceStatus.FAILED, str(exc))
            log.info("source %s failed: %s", source.id, type(exc).__name__)
            return IngestOutcome.FAILED

    async def fail(self, source_id: uuid.UUID, message: str | None = None) -> None:
        await self._repository.set_status(
            source_id, SourceStatus.FAILED, message or self.UNEXPECTED_ERROR
        )

    async def requeue_status(self, source_id: uuid.UUID) -> None:
        await self._repository.set_status(source_id, SourceStatus.QUEUED)

    async def _run(self, source: SourceRecord) -> IngestOutcome:
        await self._repository.set_status(source.id, SourceStatus.CONVERTING)
        extra = await self._repository.restricted_patterns(source.bot_id)
        converted = await self._convert(source, extra)
        await self._repository.set_status(source.id, SourceStatus.EMBEDDING)
        embeddings = await self._embed(converted)
        stored = await asyncio.to_thread(self._store_images, source, converted)
        status, unused = await self._repository.replace_content(
            source, converted, embeddings, stored
        )
        for path in unused:
            await asyncio.to_thread(self._media.delete, path)
        await self._refresh_summary(source)
        return IngestOutcome(status.value)

    async def _convert(self, source: SourceRecord, extra: list[str]) -> ConvertedSource:
        async def on_stage(stage: str) -> None:
            await self._repository.set_status(source.id, self.STAGES[stage])

        if source.kind is SourceKind.FILE:
            if not source.upload_path:
                raise CorruptSourceError("The uploaded file is missing.")
            data = await asyncio.to_thread(self._media.read, source.upload_path)
            name = source.filename or source.upload_path
            return await self._processor.process_file(name, data, extra, on_stage)
        return await self._processor.process_url(
            source.origin, self._crawl_settings(source), extra, on_stage
        )

    def _crawl_settings(self, source: SourceRecord) -> CrawlSettings:
        values = {k: source.settings[k] for k in self.CRAWL_KEYS if k in source.settings}
        try:
            return CrawlSettings.model_validate(
                {**values, "crawl": source.kind is SourceKind.CRAWL}
            )
        except ValidationError as exc:
            raise CorruptSourceError("The crawl settings are not valid.") from exc

    async def _embed(self, converted: ConvertedSource) -> list[list[float]]:
        texts = [c.contextualized_text or c.text for c in converted.chunks]
        vectors = await self._embedder.embed_documents(texts)
        if len(vectors) != len(texts) or any(len(v) != self._embedder.DIMENSIONS for v in vectors):
            raise RuntimeError("embedder returned unexpected output")
        return vectors

    def _store_images(self, source: SourceRecord, converted: ConvertedSource) -> list[StoredImage]:
        stored = []
        for image in converted.images:
            path, digest = self._media.save_image(str(source.bot_id), image.data, image.mime)
            stored.append(StoredImage(path=path, sha256=digest))
        return stored

    async def _refresh_summary(self, source: SourceRecord) -> None:
        try:
            await self._repository.refresh_topic_summary(source.bot_id)
        except Exception:
            log.warning("topic summary refresh failed for bot %s", source.bot_id)
