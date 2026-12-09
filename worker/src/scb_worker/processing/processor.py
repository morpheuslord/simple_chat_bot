"""Ties conversion, chunking, image extraction and screening into one result."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from scb_core.knowledge import ConvertedSource, ImageDraft
from scb_core.screening import SensitivityScanner

from scb_worker.processing.chunker import ChunkedDocument, KnowledgeChunker
from scb_worker.processing.converter import SourceConverter, SourceFormat
from scb_worker.processing.crawler import WebCrawler
from scb_worker.processing.errors import EmptySourceError, SourceError
from scb_worker.processing.images import ImageExtractor
from scb_worker.processing.limits import CrawlSettings
from scb_worker.processing.tabular import TabularRenderer

StageCallback = Callable[[str], Awaitable[None]]


class SourceProcessor:
    """Turns an uploaded file or a URL into a screened `ConvertedSource`.

    `on_stage` (optional) hears "converting", "ocr" (PDFs and images only) and "screening",
    so the job runner can show progress. Heavy work runs in a thread, off the event loop.
    """

    MAX_TOPIC_HINTS = 20

    def __init__(
        self,
        converter: SourceConverter | None = None,
        tabular: TabularRenderer | None = None,
        chunker: KnowledgeChunker | None = None,
        images: ImageExtractor | None = None,
        crawler: WebCrawler | None = None,
        scanner: SensitivityScanner | None = None,
    ) -> None:
        self._converter = converter or SourceConverter()
        self._tabular = tabular or TabularRenderer()
        self._chunker = chunker or KnowledgeChunker()
        self._images = images or ImageExtractor()
        self._crawler = crawler or WebCrawler()
        self._scanner = scanner or SensitivityScanner()

    async def process_file(
        self,
        filename: str,
        data: bytes,
        extra_patterns: list[str] | None = None,
        on_stage: StageCallback | None = None,
    ) -> ConvertedSource:
        await self._announce(on_stage, "converting")
        fmt = await asyncio.to_thread(self._converter.detect, filename, data)
        if fmt in {SourceFormat.PDF, SourceFormat.IMAGE}:
            await self._announce(on_stage, "ocr")
        result = await asyncio.to_thread(self._convert_file, filename, data)
        return await self._finish(result, extra_patterns, on_stage)

    async def process_url(
        self,
        url: str,
        settings: CrawlSettings | None = None,
        extra_patterns: list[str] | None = None,
        on_stage: StageCallback | None = None,
    ) -> ConvertedSource:
        settings = settings or CrawlSettings()
        await self._announce(on_stage, "converting")
        if settings.crawl:
            crawled = await self._crawler.crawl(url, settings)
            pages, skipped = crawled.pages, crawled.skipped
        else:
            pages, skipped = [await self._crawler.fetch_page(url, settings)], {}
        result = ConvertedSource(
            warnings=[f"Skipped {u}: {why}" for u, why in skipped.items()],
        )
        for page in pages:
            try:
                part = await asyncio.to_thread(self._convert_page, page.html, page.url)
            except SourceError as exc:
                result.warnings.append(f"Could not convert {page.url}: {exc}")
                continue
            self._append(result, part)
            result.title = result.title or page.title
        if not result.chunks:
            raise EmptySourceError("No readable text was found on the fetched pages.")
        return await self._finish(result, extra_patterns, on_stage)

    # Blocking steps (run in a thread)

    def _convert_file(self, filename: str, data: bytes) -> ConvertedSource:
        fmt = self._converter.detect(filename, data)
        if fmt is SourceFormat.CSV:
            chunks = self._tabular.render_csv(data, title=filename)
            return ConvertedSource(chunks=chunks, title=filename)
        if fmt is SourceFormat.XLSX:
            return ConvertedSource(chunks=self._tabular.render_xlsx(data), title=filename)
        document = self._converter.convert(filename, data)
        chunked = self._chunker.chunk(document)
        images = self._images.extract(document, chunked)
        if fmt is SourceFormat.IMAGE:
            text = "\n".join(c.text for c in chunked.chunks)
            mime = self._converter.image_mime(data)
            images = [self._images.from_upload(data, mime, text, chunked.chunks)]
        if not chunked.chunks and not images:
            raise EmptySourceError("No readable text was found in the file.")
        return ConvertedSource(
            chunks=chunked.chunks,
            images=images,
            title=document.name,
            topic_hints=self._hints(chunked),
        )

    def _convert_page(self, html: bytes, url: str) -> ConvertedSource:
        document = self._converter.convert_html(html, url)
        chunked = self._chunker.chunk(document)
        for chunk in chunked.chunks:
            chunk.location.url = url
        return ConvertedSource(chunks=chunked.chunks, topic_hints=self._hints(chunked))

    def _hints(self, chunked: ChunkedDocument) -> list[str]:
        seen: dict[str, None] = {}
        for chunk in chunked.chunks:
            if chunk.headings:
                seen.setdefault(chunk.headings[0], None)
        return list(seen)[: self.MAX_TOPIC_HINTS]

    @staticmethod
    def _append(target: ConvertedSource, part: ConvertedSource) -> None:
        offset = len(target.chunks)
        for chunk in part.chunks:
            chunk.ordinal += offset
            target.chunks.append(chunk)
        for image in part.images:
            image.nearby_chunk_ordinals = [o + offset for o in image.nearby_chunk_ordinals]
            target.images.append(image)
        for hint in part.topic_hints:
            if (
                hint not in target.topic_hints
                and len(target.topic_hints) < SourceProcessor.MAX_TOPIC_HINTS
            ):
                target.topic_hints.append(hint)

    # Screening

    async def _finish(
        self,
        result: ConvertedSource,
        extra_patterns: list[str] | None,
        on_stage: StageCallback | None,
    ) -> ConvertedSource:
        await self._announce(on_stage, "screening")
        await asyncio.to_thread(self._screen, result, extra_patterns or [])
        return result

    def _screen(self, result: ConvertedSource, extra: list[str]) -> None:
        for chunk in result.chunks:
            chunk.screen_reasons = self._scanner.scan(chunk.text, extra).reasons
        for image in result.images:
            image.screen_reasons = self._scanner.scan(self._image_text(image), extra).reasons

    @staticmethod
    def _image_text(image: ImageDraft) -> str:
        return "\n".join(part for part in (image.caption, image.ocr_text) if part)

    @staticmethod
    async def _announce(on_stage: StageCallback | None, stage: str) -> None:
        if on_stage is not None:
            await on_stage(stage)
