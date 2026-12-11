"""Page-by-page look at a PDF: which pages need OCR, and page pictures for answers."""

from __future__ import annotations

import io
import logging
import re
from typing import Any, ClassVar

import pypdfium2 as pdfium  # type: ignore[import-untyped]
import pypdfium2.raw as pdfium_c  # type: ignore[import-untyped]
from pydantic import BaseModel, Field

from scb_worker.processing.limits import PdfOcrPolicy, ProcessingLimits

log = logging.getLogger(__name__)


class PageText(BaseModel):
    """The measurements that decide whether a page's own text can be trusted."""

    page: int = Field(ge=1)
    chars: int = 0
    garbage_ratio: float = 0.0
    word_ratio: float = 1.0
    image_coverage: float = 0.0


class PageQuality(PageText):
    """A measured page and the decision taken for it."""

    needs_ocr: bool = False
    reason: str | None = None


class PageQualityJudge:
    """Applies the OCR policy to one page's measurements. No PDF library involved."""

    WORD: ClassVar[re.Pattern[str]] = re.compile(r"[\W_]*(?:[^\W\d_]{2,}|\d+)[\W_]*")
    MIN_TOKENS_FOR_WORD_RATIO: ClassVar[int] = 8

    def __init__(self, policy: PdfOcrPolicy | None = None) -> None:
        self._policy = policy or PdfOcrPolicy()

    def measure(self, page: int, text: str, image_coverage: float) -> PageText:
        visible = [c for c in text if not c.isspace()]
        garbage = sum(1 for c in visible if self._is_garbage(c)) + 5 * text.count("(cid:")
        tokens = text.split()
        words = sum(1 for t in tokens if self.WORD.fullmatch(t))
        return PageText(
            page=page,
            chars=len(visible),
            garbage_ratio=min(1.0, garbage / len(visible)) if visible else 0.0,
            word_ratio=words / len(tokens) if tokens else 0.0,
            image_coverage=max(0.0, min(1.0, image_coverage)),
        )

    def judge(self, measured: PageText) -> PageQuality:
        policy = self._policy
        reason: str | None = None
        if measured.chars < policy.min_chars:
            reason = "no text layer"
        elif measured.garbage_ratio > policy.max_garbage_ratio:
            reason = "garbled text layer"
        elif (
            measured.word_ratio < policy.min_word_ratio
            and measured.chars >= self.MIN_TOKENS_FOR_WORD_RATIO
        ):
            reason = "text layer is not words"
        elif (
            measured.image_coverage > policy.max_image_coverage
            and measured.chars < policy.image_page_max_chars
        ):
            reason = "scanned page"
        return PageQuality(**measured.model_dump(), needs_ocr=reason is not None, reason=reason)

    @staticmethod
    def _is_garbage(char: str) -> bool:
        code = ord(char)
        return (
            char == "�"
            or 0xE000 <= code <= 0xF8FF  # private use: glyphs without a real character
            or (code < 32 and char not in "\t\n\r")
        )


class PdfPageInspector:
    """Reads a PDF with pypdfium2 to judge each page and to render page images.

    Failures here never fail the source: a PDF pypdfium2 cannot open is left to
    Docling, which reports damaged or protected files with a proper message.
    """

    def __init__(
        self,
        limits: ProcessingLimits | None = None,
        judge: PageQualityJudge | None = None,
    ) -> None:
        self._limits = limits or ProcessingLimits()
        self._judge = judge or PageQualityJudge()

    def inspect(self, data: bytes) -> list[PageQuality]:
        """One entry per page, in order. Empty when the PDF cannot be read here."""
        try:
            document = pdfium.PdfDocument(data)
        except Exception:
            return []
        try:
            count = len(document)
            if count > self._limits.max_pages:
                return [PageQuality(page=n) for n in range(1, count + 1)]
            return [self._inspect_page(document, index) for index in range(count)]
        except Exception:
            log.info("pdf page inspection failed, using Docling defaults")
            return []
        finally:
            document.close()

    def render(self, data: bytes, pages: list[int]) -> dict[int, bytes]:
        """JPEG pictures of the given 1-based pages, scaled down to a modest width."""
        wanted = sorted(set(pages))[: self._limits.max_page_images]
        if not wanted:
            return {}
        try:
            document = pdfium.PdfDocument(data)
        except Exception:
            return {}
        rendered: dict[int, bytes] = {}
        try:
            for number in wanted:
                if number < 1 or number > len(document):
                    continue
                try:
                    rendered[number] = self._render_page(document[number - 1])
                except Exception:
                    log.info("could not render pdf page %s", number)
        finally:
            document.close()
        return rendered

    def _inspect_page(self, document: Any, index: int) -> PageQuality:
        page = document[index]
        try:
            textpage = page.get_textpage()
            try:
                text = textpage.get_text_range()
            finally:
                textpage.close()
            coverage = self._image_coverage(page)
        finally:
            page.close()
        return self._judge.judge(self._judge.measure(index + 1, text, coverage))

    @staticmethod
    def _image_coverage(page: Any) -> float:
        width, height = page.get_size()
        area = max(width * height, 1.0)
        covered = 0.0
        for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=2):
            left, bottom, right, top = obj.get_bounds()
            w = max(0.0, min(right, width) - max(left, 0.0))
            h = max(0.0, min(top, height) - max(bottom, 0.0))
            covered += w * h
        return float(min(1.0, covered / area))

    def _render_page(self, page: Any) -> bytes:
        try:
            bitmap = page.render(scale=self._limits.page_image_scale)
            image = bitmap.to_pil().convert("RGB")
        finally:
            page.close()
        width = self._limits.page_image_max_width
        if image.width > width:
            image = image.resize((width, max(1, round(image.height * width / image.width))))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=self._limits.page_image_quality, optimize=True)
        return buffer.getvalue()
