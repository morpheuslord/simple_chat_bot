"""Per-page OCR decisions and page pictures (pypdfium2 only, no models)."""

from __future__ import annotations

import io
import logging
import sys
import threading
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from docling.datamodel.base_models import (
    ConversionStatus,
    DoclingComponentType,
    ErrorItem,
    FailureCategory,
    InputFormat,
)
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter
from docling.pipeline.base_pipeline import BasePipeline
from docling.utils.pipeline_cache import create_pipeline_options_hash
from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TextItem,
)
from PIL import Image
from pydantic import ValidationError
from scb_core.clock import FrozenClock
from scb_worker.processing import (
    PageQuality,
    PageQualityJudge,
    PdfOcrPolicy,
    PdfPageInspector,
    ProcessingLimits,
    SourceConverter,
)
from scb_worker.processing.converter import ConversionBudget
from scb_worker.processing.errors import CorruptSourceError, SourceTooLargeError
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


class FakeResult:
    """What Docling hands back from one `convert` call."""

    def __init__(
        self, status: ConversionStatus, document: DoclingDocument, errors: list[ErrorItem]
    ) -> None:
        self.status = status
        self.document = document
        self.errors = errors

    def has_timeout_errors(self) -> bool:
        return any(e.category is FailureCategory.TIMEOUT for e in self.errors)


class FakeDocling:
    """Stands in for Docling: one text item per page in the asked range, saying how it was read.

    Pages in `drop` are left out, the way Docling leaves out a page it failed on.

    It also keeps Docling 2.157's timing contract. The "pipeline" is cached under a hash of
    the PDF format option's options and reads `document_timeout` from the options object it
    was built with. Each page costs `page_seconds` on `clock`; when the next page would go
    past the limit, the pass stops there with PARTIAL_SUCCESS and a TIMEOUT error, the
    finished pages kept, just as Docling does.
    """

    def __init__(
        self,
        full_page_ocr: bool,
        total: int,
        calls: list[Any],
        drop: frozenset[int],
        clock: FrozenClock,
        timeouts: list[float | None],
        page_seconds: float = 0.0,
        timeout_status: ConversionStatus = ConversionStatus.PARTIAL_SUCCESS,
    ) -> None:
        self._ocr = full_page_ocr
        self._total = total
        self._calls = calls
        self._drop = drop
        self._clock = clock
        self._page_seconds = page_seconds
        self._timeout_status = timeout_status
        options = PdfPipelineOptions(document_timeout=ProcessingLimits().document_timeout_s)
        self.format_to_options = {InputFormat.PDF: SimpleNamespace(pipeline_options=options)}
        self.pipelines: dict[str, PdfPipelineOptions] = {}
        self._timeouts = timeouts
        self.fail_next: Exception | None = None

    def initialize_pipeline(self, fmt: InputFormat) -> PdfPipelineOptions:
        options = self.format_to_options[fmt].pipeline_options
        return self.pipelines.setdefault(create_pipeline_options_hash(options), options)

    def convert(self, stream: Any, *, page_range: tuple[int, int], **_: Any) -> FakeResult:
        self._calls.append((self._ocr, page_range))
        limit = self.initialize_pipeline(InputFormat.PDF).document_timeout
        self._timeouts.append(limit)
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        document = DoclingDocument(name="part")
        first, last = page_range
        spent = 0.0
        for number in range(first, min(last, self._total) + 1):
            if limit is not None and spent + self._page_seconds > limit:
                self._clock.advance(limit - spent)
                timeout = ErrorItem(
                    component_type=DoclingComponentType.PIPELINE,
                    module_name="fake",
                    error_message="Pipeline stage timeout",
                    category=FailureCategory.TIMEOUT,
                )
                return FakeResult(self._timeout_status, document, [timeout])
            spent += self._page_seconds
            self._clock.advance(self._page_seconds)
            if number in self._drop:
                continue
            document.add_page(page_no=number, size=Size(width=600, height=800))
            text = f"page {number} by {'ocr' if self._ocr else 'text layer'}"
            box = BoundingBox(l=0, t=0, r=10, b=10)
            prov = ProvenanceItem(page_no=number, bbox=box, charspan=(0, len(text)))
            document.add_text(label=DocItemLabel.TEXT, text=text, prov=prov)
        return FakeResult(ConversionStatus.SUCCESS, document, [])


class FakeDoclingConverter(SourceConverter):
    """A SourceConverter whose Docling is FakeDocling: the run planning and joining are real."""

    def __init__(
        self,
        total: int,
        policy: PdfOcrPolicy | None = None,
        drop: frozenset[int] = frozenset(),
        limits: ProcessingLimits | None = None,
        page_seconds: float = 0.0,
        timeout_status: ConversionStatus = ConversionStatus.PARTIAL_SUCCESS,
    ) -> None:
        self.clock = FrozenClock()
        super().__init__(limits, policy=policy, clock=self.clock)
        self.calls: list[tuple[bool, tuple[int, int]]] = []
        # The Docling time limit each pass ran with, in the order the passes ran.
        self.timeouts: list[float | None] = []
        self.fakes: dict[bool, FakeDocling] = {}
        self._total = total
        self._drop = drop
        self._page_seconds = page_seconds
        self._timeout_status = timeout_status

    def _build_converter(self, full_page_ocr: bool) -> DocumentConverter:
        fake = FakeDocling(
            full_page_ocr,
            self._total,
            self.calls,
            self._drop,
            self.clock,
            self.timeouts,
            self._page_seconds,
            self._timeout_status,
        )
        self.fakes[full_page_ocr] = fake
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


class SignallingLock:
    """A lock that says when someone starts waiting for it, so a test can act mid-wait."""

    def __init__(self) -> None:
        self.inner = threading.Lock()
        self.waiting = threading.Event()

    def __enter__(self) -> None:
        self.waiting.set()
        self.inner.acquire()

    def __exit__(self, *_: object) -> None:
        self.inner.release()


class StubPipeline:
    """Takes the place of Docling's PDF pipeline so the real cache can be checked, no models."""

    def __init__(self, pipeline_options: PdfPipelineOptions) -> None:
        self.pipeline_options = pipeline_options


class TestConversionBudget:
    """WORKER_DOCUMENT_TIMEOUT_S covers every Docling pass of one document, counted from
    when conversion starts, and a pass Docling stops for time is never kept."""

    LIMIT = 1200.0

    def pages(self, flags: list[bool]) -> list[PageQuality]:
        return [PageQuality(page=i + 1, needs_ocr=f) for i, f in enumerate(flags)]

    def converter(self, total: int, **kwargs: Any) -> FakeDoclingConverter:
        kwargs.setdefault("limits", ProcessingLimits(document_timeout_s=self.LIMIT))
        return FakeDoclingConverter(total=total, **kwargs)

    # Good paths

    def test_single_pass_gets_the_whole_budget(self, samples: SampleFiles) -> None:
        converter = self.converter(3, page_seconds=100)
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False] * 3))
        assert converter.timeouts == [self.LIMIT]
        assert [page for page, _ in page_texts(document)] == [1, 2, 3]

    def test_each_pass_gets_only_what_is_left(self, samples: SampleFiles) -> None:
        converter = self.converter(4, page_seconds=100)
        flags = [False, False, True, False]
        converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        assert converter.calls == [(False, (1, 2)), (True, (3, 3)), (False, (4, 4))]
        assert converter.timeouts == [1200, 1000, 900]

    def test_retiming_never_rebuilds_the_pipeline(self, samples: SampleFiles) -> None:
        converter = self.converter(4, page_seconds=100)
        flags = [False, False, True, False]
        for _ in range(3):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        # One cached pipeline per Docling converter, however often its limit changed.
        assert {ocr: len(fake.pipelines) for ocr, fake in converter.fakes.items()} == {
            False: 1,
            True: 1,
        }

    def test_next_document_starts_with_a_full_budget(self, samples: SampleFiles) -> None:
        converter = self.converter(4, page_seconds=100)
        flags = [False, False, True, False]
        converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        converter.convert("b.pdf", samples.text_pdf([GOOD]), self.pages([False] * 4))
        # The limit left over from the last pass of a.pdf (900 s) must not stick.
        assert converter.timeouts[-1] == self.LIMIT

    def test_each_pass_is_logged(
        self, samples: SampleFiles, caplog: pytest.LogCaptureFixture
    ) -> None:
        converter = self.converter(4, page_seconds=100)
        caplog.set_level(logging.INFO, logger="scb_worker.processing.converter")
        converter.convert(
            "a.pdf", samples.text_pdf([GOOD]), self.pages([False, False, True, False])
        )
        lines = [r.getMessage() for r in caplog.records if "Docling pass" in r.getMessage()]
        assert lines == [
            "Docling pass: pages 1-2, full-page OCR off, 200.0 s (limit 1200.0 s), success",
            "Docling pass: pages 3-3, full-page OCR on, 100.0 s (limit 1000.0 s), success",
            "Docling pass: pages 4-4, full-page OCR off, 100.0 s (limit 900.0 s), success",
        ]

    # Expected errors: the budget runs out

    def test_first_pass_running_out_of_time_fails_clearly(self, samples: SampleFiles) -> None:
        # The production case: the first, OCR-heavy pass used the whole budget by itself.
        converter = self.converter(10, page_seconds=300)
        flags = [True] * 4 + [False] * 6
        with pytest.raises(SourceTooLargeError) as caught:
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        message = str(caught.value)
        assert "longer than the 20-minute limit" in message
        assert "Split it into smaller files" in message
        assert "WORKER_DOCUMENT_TIMEOUT_S (now 1200 seconds)" in message
        # No later pass was started after Docling stopped the first one.
        assert converter.calls == [(True, (1, 4))]
        assert converter.clock.now() - FrozenClock.DEFAULT_START <= timedelta(seconds=1200)

    def test_single_pass_timeout_is_not_kept_as_a_shorter_document(
        self, samples: SampleFiles
    ) -> None:
        # Docling returns PARTIAL_SUCCESS with the first pages; that must not pass for done.
        converter = self.converter(10, page_seconds=200)
        with pytest.raises(SourceTooLargeError, match="20-minute limit"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False] * 10))
        assert converter.timeouts == [self.LIMIT]

    def test_budget_running_out_mid_way_stops_at_that_pass(self, samples: SampleFiles) -> None:
        converter = self.converter(6, page_seconds=300)
        flags = [False, False, True, True, False, False]
        with pytest.raises(SourceTooLargeError, match="20-minute limit"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        # Pass 1 took 600 s, pass 2 was stopped by Docling at the 1200 s mark, pass 3 never ran.
        assert converter.calls == [(False, (1, 2)), (True, (3, 4))]
        assert converter.timeouts == [1200, 600]

    def test_budget_used_up_exactly_stops_before_the_next_pass(self, samples: SampleFiles) -> None:
        converter = self.converter(4, page_seconds=600)
        flags = [False, False, True, True]
        with pytest.raises(SourceTooLargeError, match="20-minute limit"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages(flags))
        # Pass 1 finished right on the limit; there was nothing left to start pass 2 with.
        assert converter.calls == [(False, (1, 2))]

    @pytest.mark.parametrize(
        "status",
        [ConversionStatus.SUCCESS, ConversionStatus.FAILURE, ConversionStatus.PARTIAL_SUCCESS],
    )
    def test_a_timeout_error_wins_over_whatever_status_came_with_it(
        self, samples: SampleFiles, status: ConversionStatus
    ) -> None:
        converter = self.converter(3, page_seconds=1000, timeout_status=status)
        with pytest.raises(SourceTooLargeError, match="20-minute limit"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False] * 3))

    def test_partial_success_without_a_timeout_is_still_kept(self, samples: SampleFiles) -> None:
        # A page Docling failed on (not ran out of time on) costs that page, not the source.
        converter = self.converter(3, drop=frozenset({2}))
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False] * 3))
        assert [page for page, _ in page_texts(document)] == [1, 3]

    # Lock contention

    def test_waiting_for_the_converter_is_not_charged(self, samples: SampleFiles) -> None:
        converter = self.converter(2, page_seconds=100)
        lock = SignallingLock()
        converter._lock = lock  # type: ignore[assignment]
        outcome: list[object] = []

        def convert() -> None:
            try:
                outcome.append(
                    converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, True]))
                )
            except Exception as exc:
                outcome.append(exc)

        lock.inner.acquire()  # another document is converting
        worker = threading.Thread(target=convert)
        worker.start()
        assert lock.waiting.wait(5)
        converter.clock.advance(5000)  # it takes far longer than this document's budget
        lock.inner.release()
        worker.join(5)
        assert isinstance(outcome[0], DoclingDocument)
        assert converter.timeouts == [1200, 1100]

    # Unexpected and absurd situations

    def test_docling_crashing_mid_pass_frees_the_converter(self, samples: SampleFiles) -> None:
        converter = self.converter(2)
        converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, False]))
        converter.fakes[False].fail_next = RuntimeError("Stage ocr stopped during its model call")
        with pytest.raises(CorruptSourceError):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, False]))
        # The lock was released and the next document converts normally.
        document = converter.convert("b.pdf", samples.text_pdf([GOOD]), self.pages([False] * 2))
        assert [page for page, _ in page_texts(document)] == [1, 2]

    def test_a_tiny_budget_fails_with_the_same_clear_message(self, samples: SampleFiles) -> None:
        converter = self.converter(
            2, page_seconds=1, limits=ProcessingLimits(document_timeout_s=0.001)
        )
        with pytest.raises(SourceTooLargeError, match="0-second limit"):
            converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([False, True]))

    def test_a_huge_budget_lets_slow_passes_finish(self, samples: SampleFiles) -> None:
        converter = self.converter(
            3, page_seconds=86_400, limits=ProcessingLimits(document_timeout_s=1e9)
        )
        document = converter.convert("a.pdf", samples.text_pdf([GOOD]), self.pages([True] * 3))
        assert [page for page, _ in page_texts(document)] == [1, 2, 3]

    @pytest.mark.parametrize("seconds", [0, -1, -1e9, float("inf"), float("-inf"), float("nan")])
    def test_nonsense_limits_are_refused(self, seconds: float) -> None:
        with pytest.raises(ValidationError):
            ProcessingLimits(document_timeout_s=seconds)

    @pytest.mark.parametrize(
        ("seconds", "label"),
        [(1200, "20-minute"), (90, "1.5-minute"), (1000, "16.7-minute"), (45, "45-second")],
    )
    def test_message_names_the_limit_in_plain_units(self, seconds: float, label: str) -> None:
        message = str(ConversionBudget(seconds, FrozenClock()).exceeded())
        assert f"the {label} limit" in message
        assert f"(now {seconds:g} seconds)" in message

    def test_budget_clock_starts_on_first_use(self) -> None:
        clock = FrozenClock()
        budget = ConversionBudget(100, clock)
        clock.advance(500)  # created long before conversion started: not charged
        assert budget.remaining() == 100
        clock.advance(30)
        assert budget.remaining() == 70
        clock.advance(1000)
        assert budget.remaining() == -930

    # The real Docling cache, with a stub pipeline in place of the models

    def test_real_docling_keeps_one_pipeline_while_the_limit_changes(self) -> None:
        converter = SourceConverter(ProcessingLimits(document_timeout_s=self.LIMIT))
        docling = converter._build_converter(full_page_ocr=False)
        for fmt in (InputFormat.PDF, InputFormat.IMAGE):
            docling.format_to_options[fmt].pipeline_cls = cast(type[BasePipeline], StubPipeline)
        converter._timed_options(docling, ocr=False).document_timeout = 42
        pipeline = docling._get_pipeline(InputFormat.PDF)
        converter._timed_options(docling, ocr=False).document_timeout = 7
        assert docling._get_pipeline(InputFormat.PDF) is pipeline
        assert isinstance(pipeline, StubPipeline)
        assert pipeline.pipeline_options.document_timeout == 7
        assert len(docling.initialized_pipelines) == 1
        # Images keep their own options, untouched by the PDF retiming.
        image = docling.format_to_options[InputFormat.IMAGE].pipeline_options
        assert image is not None and image.document_timeout == self.LIMIT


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
