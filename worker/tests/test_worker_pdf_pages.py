"""Per-page OCR decisions and page pictures (pypdfium2 only, no models)."""

from __future__ import annotations

import io
import sys
from types import SimpleNamespace
from typing import Any, cast

import pytest
from docling.datamodel.base_models import ConversionStatus
from docling.document_converter import DocumentConverter
from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TextItem,
)
from PIL import Image
from scb_worker.processing import (
    PageQuality,
    PageQualityJudge,
    PdfOcrPolicy,
    PdfPageInspector,
    ProcessingLimits,
    SourceConverter,
)
from scb_worker.processing.errors import SourceTooLargeError
from worker_samples import SampleFiles

GOOD = "Refunds are processed within five working days of the request being approved."


@pytest.fixture(scope="module")
def samples() -> SampleFiles:
    return SampleFiles()


class TestPageQualityJudge:
    judge = PageQualityJudge()

    def decide(self, text: str, coverage: float = 0.0) -> PageQuality:
        return self.judge.judge(self.judge.measure(1, text, coverage))

    def test_good_text_layer_is_kept(self) -> None:
        page = self.decide(GOOD * 3)
        assert not page.needs_ocr and page.reason is None

    @pytest.mark.parametrize("text", ["", "   \n ", "Page 3"])
    def test_empty_or_tiny_text_layer_is_ocrd(self, text: str) -> None:
        page = self.decide(text)
        assert page.needs_ocr and page.reason == "no text layer"

    def test_replacement_and_private_use_glyphs_are_garbage(self) -> None:
        page = self.decide("� " * 30 + GOOD)
        assert page.needs_ocr and page.reason == "garbled text layer"

    def test_cid_codes_are_garbage(self) -> None:
        page = self.decide("(cid:12)(cid:44)(cid:91) " * 20)
        assert page.needs_ocr

    def test_symbol_soup_is_not_words(self) -> None:
        page = self.decide("#$% @@! ^^& *() ;;; ~~~ " * 10)
        assert page.needs_ocr and page.reason == "text layer is not words"

    def test_scan_with_a_thin_invisible_layer_is_ocrd(self) -> None:
        page = self.decide("Scanned by Office Copier 2000 on Monday morning", coverage=0.95)
        assert page.needs_ocr and page.reason == "scanned page"

    def test_brochure_with_background_picture_keeps_its_text(self) -> None:
        assert not self.decide(GOOD * 4, coverage=1.0).needs_ocr

    def test_numbers_count_as_words(self) -> None:
        assert not self.decide("Invoice 2024 total 1999 paid 31 12 2024 thanks " * 5).needs_ocr

    def test_policy_is_tunable(self) -> None:
        strict = PageQualityJudge(PdfOcrPolicy(min_chars=10_000))
        assert strict.judge(strict.measure(1, GOOD, 0.0)).needs_ocr


class FakeDocling:
    """Stands in for Docling: one text item per page in the asked range, saying how it was read.

    Pages in `drop` are left out, the way Docling leaves out a page it failed on.
    """

    def __init__(
        self, full_page_ocr: bool, total: int, calls: list[Any], drop: frozenset[int]
    ) -> None:
        self._ocr = full_page_ocr
        self._total = total
        self._calls = calls
        self._drop = drop

    def convert(self, stream: Any, *, page_range: tuple[int, int], **_: Any) -> SimpleNamespace:
        self._calls.append((self._ocr, page_range))
        document = DoclingDocument(name="part")
        first, last = page_range
        for number in range(first, min(last, self._total) + 1):
            if number in self._drop:
                continue
            document.add_page(page_no=number, size=Size(width=600, height=800))
            text = f"page {number} by {'ocr' if self._ocr else 'text layer'}"
            box = BoundingBox(l=0, t=0, r=10, b=10)
            prov = ProvenanceItem(page_no=number, bbox=box, charspan=(0, len(text)))
            document.add_text(label=DocItemLabel.TEXT, text=text, prov=prov)
        return SimpleNamespace(status=ConversionStatus.SUCCESS, errors=[], document=document)


class FakeDoclingConverter(SourceConverter):
    """A SourceConverter whose Docling is FakeDocling: the run planning and joining are real."""

    def __init__(
        self, total: int, policy: PdfOcrPolicy | None = None, drop: frozenset[int] = frozenset()
    ) -> None:
        super().__init__(policy=policy)
        self.calls: list[tuple[bool, tuple[int, int]]] = []
        self._total = total
        self._drop = drop

    def _build_converter(self, full_page_ocr: bool) -> DocumentConverter:
        fake = FakeDocling(full_page_ocr, self._total, self.calls, self._drop)
        return cast(DocumentConverter, fake)


def page_texts(document: DoclingDocument) -> list[tuple[int, str]]:
    return [
        (item.prov[0].page_no, item.text)
        for item, _ in document.iterate_items()
        if isinstance(item, TextItem)
    ]


class TestOcrRuns:
    def pages(self, flags: list[bool]) -> list[PageQuality]:
        return [PageQuality(page=i + 1, needs_ocr=f) for i, f in enumerate(flags)]

    def test_consecutive_pages_share_a_run(self) -> None:
        runs = SourceConverter.ocr_runs(self.pages([False, False, True, True, False]))
        assert runs == [(1, 2, False), (3, 4, True), (5, 5, False)]

    def test_single_decision(self) -> None:
        assert SourceConverter.ocr_runs(self.pages([True] * 3)) == [(1, 3, True)]
        assert SourceConverter.ocr_runs([]) == []

    def test_order_does_not_matter(self) -> None:
        pages = list(reversed(self.pages([False, True])))
        assert SourceConverter.ocr_runs(pages) == [(1, 1, False), (2, 2, True)]

    def test_few_runs_keep_their_own_decision(self) -> None:
        plan = SourceConverter.plan_runs(self.pages([False] * 8 + [True, True]), PdfOcrPolicy())
        assert plan == [(1, 8, False), (9, 10, True)]

    def test_alternating_pages_collapse_to_one_ocr_pass(self) -> None:
        flags = [i % 2 == 0 for i in range(300)]
        plan = SourceConverter.plan_runs(self.pages(flags), PdfOcrPolicy())
        assert plan == [(1, 300, True)]

    def test_mostly_scanned_document_gets_one_ocr_pass(self) -> None:
        plan = SourceConverter.plan_runs(self.pages([False, True, True]), PdfOcrPolicy())
        assert plan == [(1, 3, True)]

    def test_half_scanned_document_keeps_its_text_layer(self) -> None:
        # One scan in two pages is not "mostly scanned": the good page is not OCR'd.
        plan = SourceConverter.plan_runs(self.pages([False, True]), PdfOcrPolicy())
        assert plan == [(1, 1, False), (2, 2, True)]
        # Three scans in five pages are.
        flags = [False, True, True, False, True]
        assert SourceConverter.plan_runs(self.pages(flags), PdfOcrPolicy()) == [(1, 5, True)]

    def test_run_limit_is_tunable(self) -> None:
        pages = self.pages([False] * 6 + [True] + [False] * 6 + [True])
        assert len(SourceConverter.plan_runs(pages, PdfOcrPolicy())) == 4
        assert SourceConverter.plan_runs(pages, PdfOcrPolicy(max_ocr_runs=3)) == [(1, 14, True)]

    def test_single_run_and_empty_are_untouched(self) -> None:
        assert SourceConverter.plan_runs(self.pages([False] * 3), PdfOcrPolicy()) == [(1, 3, False)]
        assert SourceConverter.plan_runs([], PdfOcrPolicy()) == []

    def test_too_many_pages_is_refused_before_conversion(self, samples: SampleFiles) -> None:
        converter = SourceConverter(ProcessingLimits(max_pages=1))
        with pytest.raises(SourceTooLargeError, match="pages"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, True]))


class TestPdfConversionKeepsEveryPage:
    """Both plans (a pass per run, or one full OCR pass) must return every page's text."""

    def pages(self, flags: list[bool]) -> list[PageQuality]:
        return [PageQuality(page=i + 1, needs_ocr=f) for i, f in enumerate(flags)]

    def test_each_run_is_converted_once_and_joined_in_page_order(
        self, samples: SampleFiles
    ) -> None:
        converter = FakeDoclingConverter(total=4)
        flags = [False, False, True, False]
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        # Docling page ranges are 1-based and inclusive.
        assert converter.calls == [(False, (1, 2)), (True, (3, 3)), (False, (4, 4))]
        assert page_texts(document) == [
            (1, "page 1 by text layer"),
            (2, "page 2 by text layer"),
            (3, "page 3 by ocr"),
            (4, "page 4 by text layer"),
        ]
        assert sorted(document.pages) == [1, 2, 3, 4]
        assert document.name == "a.pdf"

    def test_half_scanned_pdf_ocrs_only_the_scanned_page(self, samples: SampleFiles) -> None:
        converter = FakeDoclingConverter(total=2)
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, True]))
        assert converter.calls == [(False, (1, 1)), (True, (2, 2))]
        assert page_texts(document) == [(1, "page 1 by text layer"), (2, "page 2 by ocr")]

    def test_mostly_scanned_pdf_gets_one_full_ocr_pass_over_every_page(
        self, samples: SampleFiles
    ) -> None:
        converter = FakeDoclingConverter(total=3)
        flags = [False, True, True]
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        assert converter.calls == [(True, (1, sys.maxsize))]
        assert page_texts(document) == [(n, f"page {n} by ocr") for n in (1, 2, 3)]

    def test_too_many_runs_get_one_full_ocr_pass(self, samples: SampleFiles) -> None:
        converter = FakeDoclingConverter(total=5, policy=PdfOcrPolicy(max_ocr_runs=2))
        flags = [False, True, False, False, False]
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        assert [ocr for ocr, _ in converter.calls] == [True]
        assert [page for page, _ in page_texts(document)] == [1, 2, 3, 4, 5]

    def test_a_page_lost_in_one_run_does_not_shift_later_pages(self, samples: SampleFiles) -> None:
        # Docling dropped page 2; concatenate would otherwise renumber page 3 as page 2.
        converter = FakeDoclingConverter(total=4, drop=frozenset({2}))
        flags = [False, False, True, True]
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        assert page_texts(document) == [
            (1, "page 1 by text layer"),
            (3, "page 3 by ocr"),
            (4, "page 4 by ocr"),
        ]

    def test_a_run_that_lost_every_page_keeps_the_numbering(self, samples: SampleFiles) -> None:
        converter = FakeDoclingConverter(
            total=3, drop=frozenset({1}), policy=PdfOcrPolicy(full_ocr_share=1)
        )
        flags = [False, True, True]
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        assert converter.calls == [(False, (1, 1)), (True, (2, 3))]
        assert page_texts(document) == [(2, "page 2 by ocr"), (3, "page 3 by ocr")]


class TestPdfPageInspector:
    def test_text_pdf_keeps_its_text_layer(self, samples: SampleFiles) -> None:
        [page] = PdfPageInspector().inspect(samples.text_pdf([GOOD, GOOD]))
        assert page.page == 1 and not page.needs_ocr and page.chars > 40

    def test_scanned_pdf_needs_ocr_on_every_page(self, samples: SampleFiles) -> None:
        pages = PdfPageInspector().inspect(samples.scanned_pdf(["Delivery in three days"], pages=3))
        assert [p.page for p in pages] == [1, 2, 3]
        assert all(p.needs_ocr for p in pages)
        assert all(p.image_coverage > 0.5 for p in pages)

    def test_mixed_pdf_is_decided_page_by_page(self, samples: SampleFiles) -> None:
        pdf = samples.mixed_pdf([GOOD], ["Delivery takes three days"])
        pages = PdfPageInspector().inspect(pdf)
        assert [(p.page, p.needs_ocr) for p in pages] == [(1, False), (2, True)]
        assert SourceConverter.ocr_runs(pages) == [(1, 1, False), (2, 2, True)]

    @pytest.mark.parametrize("data", [b"", b"%PDF-1.4 garbage", b"not a pdf at all"])
    def test_unreadable_pdf_gives_no_decision(self, data: bytes) -> None:
        assert PdfPageInspector().inspect(data) == []

    def test_more_pages_than_allowed_are_not_measured(self, samples: SampleFiles) -> None:
        inspector = PdfPageInspector(ProcessingLimits(max_pages=1))
        pages = inspector.inspect(samples.scanned_pdf(["x"], pages=2))
        assert len(pages) == 2 and not any(p.needs_ocr for p in pages)

    def test_render_makes_small_jpegs(self, samples: SampleFiles) -> None:
        limits = ProcessingLimits(page_image_max_width=300, max_page_images=50)
        rendered = PdfPageInspector(limits).render(samples.text_pdf([GOOD]), [1, 1, 7, 0])
        assert list(rendered) == [1]
        image = Image.open(io.BytesIO(rendered[1]))
        assert image.format == "JPEG" and image.width == 300

    def test_render_respects_the_page_image_cap(self, samples: SampleFiles) -> None:
        pdf = samples.scanned_pdf(["x"], pages=3)
        assert (
            len(PdfPageInspector(ProcessingLimits(max_page_images=2)).render(pdf, [1, 2, 3])) == 2
        )
        assert PdfPageInspector(ProcessingLimits(max_page_images=0)).render(pdf, [1]) == {}

    def test_render_of_garbage_is_empty(self) -> None:
        assert PdfPageInspector().render(b"junk", [1]) == {}
