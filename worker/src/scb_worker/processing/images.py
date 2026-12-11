"""Figures and uploaded images as knowledge images, linked to nearby chunks."""

from __future__ import annotations

import io
from typing import ClassVar

from docling_core.types.doc import DoclingDocument, PictureItem, TextItem
from scb_core.knowledge import ChunkDraft, ImageDraft, SourceLocation

from scb_worker.processing.chunker import ChunkedDocument
from scb_worker.processing.limits import ProcessingLimits


class ImageExtractor:
    """Pulls figures out of a converted document.

    OCR text is the text Docling found inside the figure's area. Each figure
    links to the chunks closest to it in reading order, on the same page when
    page numbers exist.
    """

    LINKS_PER_IMAGE: ClassVar[int] = 2
    LINKS_PER_PAGE: ClassVar[int] = 20
    PAGE_TEXT_CHARS: ClassVar[int] = 4000
    INSIDE_RATIO: ClassVar[float] = 0.8

    def __init__(self, limits: ProcessingLimits | None = None) -> None:
        self._limits = limits or ProcessingLimits()

    def extract(self, document: DoclingDocument, chunked: ChunkedDocument) -> list[ImageDraft]:
        order = {item.self_ref: i for i, (item, _) in enumerate(document.iterate_items())}
        drafts: list[ImageDraft] = []
        for picture in document.pictures:
            if len(drafts) >= self._limits.max_images_per_source:
                break
            draft = self._draft(document, picture, order, chunked)
            if draft is not None:
                drafts.append(draft)
        return drafts

    def from_upload(
        self, data: bytes, mime: str, text: str, chunks: list[ChunkDraft]
    ) -> ImageDraft:
        """An uploaded image is itself a knowledge image; its OCR text is the document text."""
        return ImageDraft(
            data=data,
            mime=mime,
            kind="upload",
            ocr_text=text.strip() or None,
            location=SourceLocation(page=1),
            nearby_chunk_ordinals=[c.ordinal for c in chunks[: self.LINKS_PER_IMAGE]],
        )

    def page_images(
        self, rendered: dict[int, bytes], chunks: list[ChunkDraft], room: int
    ) -> list[ImageDraft]:
        """Rendered pages as knowledge images, each linked to the chunks on that page.

        The page's text goes in `ocr_text` so screening sees what the picture shows.
        """
        drafts: list[ImageDraft] = []
        for page in sorted(rendered)[: max(room, 0)]:
            on_page = [c for c in chunks if c.location.page == page]
            text = "\n".join(c.text for c in on_page)[: self.PAGE_TEXT_CHARS].strip()
            drafts.append(
                ImageDraft(
                    data=rendered[page],
                    mime="image/jpeg",
                    kind="page",
                    caption=f"Page {page}",
                    ocr_text=text or None,
                    location=SourceLocation(page=page),
                    nearby_chunk_ordinals=[c.ordinal for c in on_page[: self.LINKS_PER_PAGE]],
                )
            )
        return drafts

    def _draft(
        self,
        document: DoclingDocument,
        picture: PictureItem,
        order: dict[str, int],
        chunked: ChunkedDocument,
    ) -> ImageDraft | None:
        image = picture.get_image(document)
        if image is None or min(image.size) < self._limits.min_image_side_px:
            return None
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
        prov = picture.prov[0] if picture.prov else None
        location = SourceLocation(
            page=prov.page_no if prov else None,
            bbox=(prov.bbox.l, prov.bbox.t, prov.bbox.r, prov.bbox.b) if prov else None,
        )
        return ImageDraft(
            data=buffer.getvalue(),
            mime="image/png",
            caption=picture.caption_text(document).strip() or None,
            ocr_text=self._inner_text(document, picture) or None,
            location=location,
            nearby_chunk_ordinals=self._nearest(
                order.get(picture.self_ref, 0), location.page, chunked
            ),
        )

    def _inner_text(self, document: DoclingDocument, picture: PictureItem) -> str:
        if not picture.prov:
            return ""
        page, box = picture.prov[0].page_no, picture.prov[0].bbox
        lines: list[str] = []
        for text in document.texts:
            if not isinstance(text, TextItem) or not text.text.strip():
                continue
            for prov in text.prov:
                if (
                    prov.page_no == page
                    and prov.bbox.intersection_over_self(box) >= self.INSIDE_RATIO
                ):
                    lines.append(text.text.strip())
                    break
        return "\n".join(lines)

    def _nearest(self, position: int, page: int | None, chunked: ChunkedDocument) -> list[int]:
        scored: list[tuple[int, int]] = []
        for chunk, (start, end) in zip(chunked.chunks, chunked.spans, strict=True):
            if page is not None and chunk.location.page not in (None, page):
                continue
            distance = (
                0 if start <= position <= end else min(abs(start - position), abs(end - position))
            )
            scored.append((distance, chunk.ordinal))
        scored.sort()
        return sorted(ordinal for _, ordinal in scored[: self.LINKS_PER_IMAGE])
