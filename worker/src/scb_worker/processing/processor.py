"""Ties conversion, chunking, image extraction and screening into one result."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

from bs4 import BeautifulSoup
from docling_core.types.doc import DoclingDocument, TitleItem
from scb_core.knowledge.models import (
    ChunkDraft,
    ConvertedSource,
    GraphDraft,
    ImageDraft,
    SourceLocation,
)
from scb_core.screening import SensitivityScanner

from scb_worker.processing.chunker import ChunkedDocument, KnowledgeChunker
from scb_worker.processing.contextual import ContextualRetrieval
from scb_worker.processing.converter import SourceConverter, SourceFormat
from scb_worker.processing.crawler import FetchedPage, WebCrawler
from scb_worker.processing.errors import EmptySourceError, SourceError
from scb_worker.processing.html import (
    CharsetDetector,
    ExtractedPage,
    HtmlExtractor,
    RepeatedBlockFilter,
)
from scb_worker.processing.images import ImageExtractor
from scb_worker.processing.limits import CrawlSettings, ProcessingLimits
from scb_worker.processing.ontology import LlmRelations, OntologyExtractor
from scb_worker.processing.pdf import PageQuality, PdfPageInspector
from scb_worker.processing.tabular import TabularRenderer

StageCallback = Callable[[str], Awaitable[None]]

log = logging.getLogger(__name__)


class SourceProcessor:
    """Turns an uploaded file or a URL into a screened `ConvertedSource`.

    `on_stage` (optional) hears "converting", "ocr" (when a page or image is OCR'd) and
    "screening", so the job runner can show progress. Heavy work runs in a thread, off
    the event loop. After screening, the source's slice of the knowledge graph is built
    (`result.graph`); a failure there costs the graph, never the source.
    """

    MAX_TOPIC_HINTS = 20
    MAX_JSON_LD = 50
    MAX_FAQ_ANSWER_CHARS: ClassVar[int] = 2000

    def __init__(
        self,
        converter: SourceConverter | None = None,
        tabular: TabularRenderer | None = None,
        chunker: KnowledgeChunker | None = None,
        images: ImageExtractor | None = None,
        crawler: WebCrawler | None = None,
        scanner: SensitivityScanner | None = None,
        html: HtmlExtractor | None = None,
        repeated: RepeatedBlockFilter | None = None,
        pdf: PdfPageInspector | None = None,
        contextual: ContextualRetrieval | None = None,
        limits: ProcessingLimits | None = None,
        ontology: OntologyExtractor | None = None,
        relations: LlmRelations | None = None,
    ) -> None:
        self._limits = limits or ProcessingLimits()
        self._converter = converter or SourceConverter(self._limits)
        self._tabular = tabular or TabularRenderer(self._limits)
        self._chunker = chunker or KnowledgeChunker(self._limits.max_chunk_tokens)
        self._images = images or ImageExtractor(self._limits)
        self._crawler = crawler or WebCrawler()
        self._scanner = scanner or SensitivityScanner()
        self._html = html or HtmlExtractor()
        self._repeated = repeated or RepeatedBlockFilter()
        self._pdf = pdf or PdfPageInspector(self._limits)
        self._contextual = contextual or ContextualRetrieval(self._chunker, scanner=self._scanner)
        self._charsets = CharsetDetector()
        self._ontology = ontology or OntologyExtractor()
        self._relations = relations or LlmRelations(self._ontology)

    async def process_file(
        self,
        filename: str,
        data: bytes,
        extra_patterns: list[str] | None = None,
        on_stage: StageCallback | None = None,
    ) -> ConvertedSource:
        await self._announce(on_stage, "converting")
        fmt = await asyncio.to_thread(self._converter.detect, filename, data)
        pages: list[PageQuality] = []
        if fmt is SourceFormat.PDF:
            pages = await asyncio.to_thread(self._pdf.inspect, data)
            # Unreadable here means Docling decides, and it may OCR: say so.
            if not pages or any(p.needs_ocr for p in pages):
                await self._announce(on_stage, "ocr")
        elif fmt is SourceFormat.IMAGE:
            await self._announce(on_stage, "ocr")
        result = await asyncio.to_thread(self._convert_file, filename, data, pages)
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
        extracted: list[tuple[ExtractedPage, set[str]]] = []
        for page in pages:
            try:
                extracted.append(await asyncio.to_thread(self._extract_page, page))
            except Exception:
                result.warnings.append(f"Could not read {page.url}: the HTML is broken.")
        # Blocks on many pages of this crawl are menus, footers and calls to action.
        repeated = self._repeated.repeated(keys for _, keys in extracted)
        for page_data, _ in extracted:
            meta = page_data.meta
            result.pages.append(meta)
            if page_data.fallback:
                result.warnings.append(
                    f"No main content found on {meta.url}: the whole page was used."
                )
            try:
                part = await asyncio.to_thread(self._convert_page, page_data, repeated)
            except SourceError as exc:
                result.warnings.append(f"Could not convert {meta.url}: {exc}")
                continue
            self._append(result, part)
            result.title = result.title or meta.title
            result.description = result.description or meta.description
        result.json_ld = self._unique_json_ld(m.json_ld for m in result.pages)
        if not result.chunks:
            raise EmptySourceError("No readable text was found on the fetched pages.")
        return await self._finish(result, extra_patterns, on_stage)

    # Blocking steps (run in a thread)

    def _convert_file(
        self, filename: str, data: bytes, pages: list[PageQuality]
    ) -> ConvertedSource:
        fmt = self._converter.detect(filename, data)
        if fmt is SourceFormat.CSV:
            chunks = self._tabular.render_csv(data, title=filename)
            return self._tabular_source(chunks, filename)
        if fmt is SourceFormat.XLSX:
            return self._tabular_source(self._tabular.render_xlsx(data), filename)
        if fmt is SourceFormat.HTML:
            page = FetchedPage(url="", html=data, encoding=self._charsets.detect(data))
            extracted, _ = self._extract_page(page)
            result = self._convert_page(extracted, set())
            result.title = extracted.meta.title or filename
            result.description = extracted.meta.description
            result.json_ld = extracted.meta.json_ld
            if not result.chunks:
                raise EmptySourceError("No readable text was found in the file.")
            return result
        document = self._converter.convert(filename, data, pages)
        title = self._document_title(document, filename)
        chunked = self._chunker.chunk(document, title)
        images = self._images.extract(document, chunked)
        warnings: list[str] = []
        if fmt is SourceFormat.IMAGE:
            text = "\n".join(c.text for c in chunked.chunks)
            mime = self._converter.image_mime(data)
            images = [self._images.from_upload(data, mime, text, chunked.chunks)]
        elif fmt is SourceFormat.PDF:
            images += self._page_images(data, chunked.chunks, len(images))
            ocr_pages = [p.page for p in pages if p.needs_ocr]
            if ocr_pages and len(ocr_pages) < len(pages):
                warnings.append(
                    f"{len(ocr_pages)} of {len(pages)} pages had no usable text and were "
                    "read with OCR."
                )
        if not chunked.chunks and not images:
            raise EmptySourceError("No readable text was found in the file.")
        return ConvertedSource(
            chunks=chunked.chunks,
            images=images,
            title=document.name,
            topic_hints=self._hints(chunked),
            warnings=warnings,
        )

    def _tabular_source(self, chunks: list[ChunkDraft], filename: str) -> ConvertedSource:
        for chunk in chunks:
            self._chunker.contextualize(chunk, filename)
        return ConvertedSource(chunks=chunks, title=filename)

    def _page_images(self, data: bytes, chunks: list[ChunkDraft], used: int) -> list[ImageDraft]:
        room = min(self._limits.max_page_images, self._limits.max_images_per_source - used)
        pages = sorted({c.location.page for c in chunks if c.location.page is not None})
        if room <= 0 or not pages:
            return []
        rendered = self._pdf.render(data, pages[:room])
        return self._images.page_images(rendered, chunks, room)

    def _extract_page(self, page: FetchedPage) -> tuple[ExtractedPage, set[str]]:
        raw = page.text()
        extracted = self._html.extract(raw, page.url or None)
        if page.url:
            extracted.meta.title = extracted.meta.title or page.title
        # Fingerprints come from the whole raw page, so a call to action that sits outside
        # <main> on most pages is still recognised on the page where it was kept.
        return extracted, self._repeated.fingerprints(raw)

    def _convert_page(self, page: ExtractedPage, repeated: set[str]) -> ConvertedSource:
        meta = page.meta
        html = self._repeated.strip(page.html, repeated)
        document = self._converter.convert_html(html.encode("utf-8"), meta.url or "page.html")
        url = meta.url or None
        chunks = self._chunker.chunk(document, meta.title, url).chunks
        for faq in self._faq_chunks(meta.json_ld, chunks, len(chunks)):
            faq.location.url = url
            self._chunker.contextualize(faq, meta.title)
            chunks.append(faq)
        return ConvertedSource(
            chunks=chunks, topic_hints=self._hints(ChunkedDocument(chunks=chunks))
        )

    def _faq_chunks(
        self, json_ld: list[dict[str, Any]], existing: list[ChunkDraft], start: int
    ) -> list[ChunkDraft]:
        """schema.org FAQPage answers become question-and-answer chunks, unless already shown."""
        seen = " ".join(" ".join(c.text for c in existing).lower().split())
        chunks: list[ChunkDraft] = []
        for question, answer in self._faq_pairs(json_ld):
            if " ".join(answer.lower().split()) in seen:
                continue
            chunks.append(
                ChunkDraft(
                    ordinal=start + len(chunks),
                    text=f"Q: {question}\nA: {answer}",
                    headings=["Frequently asked questions"],
                    location=SourceLocation(),
                )
            )
        return chunks

    def _faq_pairs(self, json_ld: list[dict[str, Any]]) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        for block in json_ld:
            kinds = block.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if "FAQPage" not in kinds:
                continue
            entries = block.get("mainEntity")
            for entry in entries if isinstance(entries, list) else [entries]:
                if not isinstance(entry, dict):
                    continue
                accepted = entry.get("acceptedAnswer")
                if isinstance(accepted, list):
                    accepted = accepted[0] if accepted else None
                question = self._plain(entry.get("name"))
                answer = self._plain(accepted.get("text") if isinstance(accepted, dict) else None)
                if question and answer:
                    pairs.append((question[:500], answer[: self.MAX_FAQ_ANSWER_CHARS]))
        return pairs

    @staticmethod
    def _plain(value: object) -> str:
        if not isinstance(value, str):
            return ""
        return " ".join(BeautifulSoup(value, "lxml").get_text(" ").split())

    @classmethod
    def _unique_json_ld(cls, groups: Any) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for group in groups:
            for item in group:
                key = json.dumps(item, sort_keys=True, default=str)
                if key not in seen and len(seen) < cls.MAX_JSON_LD:
                    seen[key] = item
        return list(seen.values())

    @staticmethod
    def _document_title(document: DoclingDocument, filename: str) -> str:
        for item, _ in document.iterate_items():
            if isinstance(item, TitleItem) and item.text.strip():
                return " ".join(item.text.split())[:120]
        return document.name or filename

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
        # Model context comes after screening: it must never see held text, and what it
        # writes is screened before the chunk can be approved.
        await self._contextual.apply(result, extra_patterns or [])
        await self._build_graph(result)
        return result

    async def _build_graph(self, result: ConvertedSource) -> None:
        try:
            result.graph = await asyncio.to_thread(self._ontology.extract, result)
            await self._relations.apply(result)
        except Exception:
            log.warning("knowledge graph extraction failed", exc_info=True)
            result.graph = GraphDraft()
            result.warnings.append("The knowledge graph could not be built for this source.")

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
