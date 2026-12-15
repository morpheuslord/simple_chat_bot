"""Source validation and Docling conversion (CPU only, RapidOCR for scans and images)."""

from __future__ import annotations

import io
import logging
import sys
import threading
import zipfile
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, cast

from docling.datamodel.backend_options import HTMLBackendOptions
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import (
    AcceleratorOptions,
    OcrMode,
    PdfPipelineOptions,
    RapidOcrOptions,
    TableStructureOptions,
)
from docling.document_converter import (
    DocumentConverter,
    HTMLFormatOption,
    ImageFormatOption,
    PdfFormatOption,
)
from docling_core.types.doc import DocItemLabel, DoclingDocument, PageItem, Size
from docling_core.types.io import DocumentStream
from PIL import Image
from scb_core.clock import Clock

from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
    SourceTooLargeError,
    UnsupportedFormatError,
)
from scb_worker.processing.limits import PdfOcrPolicy, ProcessingLimits
from scb_worker.processing.pdf import PageQuality

log = logging.getLogger(__name__)


class SourceFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    XLSX = "xlsx"
    CSV = "csv"
    TXT = "txt"
    MD = "md"
    HTML = "html"
    IMAGE = "image"

    @property
    def is_tabular(self) -> bool:
        return self in {SourceFormat.CSV, SourceFormat.XLSX}


class ConversionBudget:
    """How long one document may spend in Docling, across every pass it needs.

    The allowance comes from `ProcessingLimits.document_timeout_for`: a base for every
    document plus a little for each page, up to the ceiling the job timeout leaves room for.

    The clock starts the first time `remaining()` is asked, which happens once the pass
    holds the converter, so time spent queued behind another document is not charged.
    """

    SETTING: ClassVar[str] = "WORKER_DOCUMENT_TIMEOUT_S"
    PER_PAGE_SETTING: ClassVar[str] = "WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S"
    CEILING_SETTING: ClassVar[str] = "WORKER_JOB_TIMEOUT_S"

    def __init__(self, limits: ProcessingLimits, clock: Clock, pages: int = 0) -> None:
        self.pages = max(pages, 0)
        self.seconds = limits.document_timeout_for(self.pages)
        self._limits = limits
        self._clock = clock
        self._started: datetime | None = None

    def remaining(self) -> float:
        """Seconds left, starting the clock on the first call."""
        now = self._clock.now()
        if self._started is None:
            self._started = now
        return self.seconds - (now - self._started).total_seconds()

    def exceeded(self) -> SourceTooLargeError:
        """The error an admin sees when the time runs out, with what they can do about it."""
        if self.seconds >= 60:
            limit = f"{round(self.seconds / 60, 1):g}-minute"
        else:
            limit = f"{round(self.seconds, 1):g}-second"
        return SourceTooLargeError(
            f"Converting this file took longer than the {limit} limit on this server, so it "
            "was stopped. Split it into smaller files, or ask whoever runs the server to "
            f"raise {self._setting_to_raise()}."
        )

    def _setting_to_raise(self) -> str:
        """Name the setting that actually decided this document's limit, with its value."""
        limits = self._limits
        base, per_page = limits.document_timeout_s, limits.document_timeout_per_page_s
        if self.seconds < base + per_page * self.pages:
            # The ceiling won: only a longer job makes room for a longer conversion.
            return (
                f"{self.CEILING_SETTING}, which caps conversion at "
                f"{limits.max_document_timeout_s:g} seconds"
            )
        if per_page > 0 and self.pages > 0:
            return (
                f"{self.PER_PAGE_SETTING} (now {per_page:g} seconds for each of its "
                f"{self.pages} pages) or {self.SETTING} (now {base:g} seconds)"
            )
        return f"{self.SETTING} (now {base:g} seconds)"


class SourceConverter:
    """Checks a source is safe and supported, then converts it to a DoclingDocument."""

    EXTENSIONS: ClassVar[dict[str, SourceFormat]] = {
        ".pdf": SourceFormat.PDF,
        ".docx": SourceFormat.DOCX,
        ".pptx": SourceFormat.PPTX,
        ".xlsx": SourceFormat.XLSX,
        ".csv": SourceFormat.CSV,
        ".txt": SourceFormat.TXT,
        ".md": SourceFormat.MD,
        ".markdown": SourceFormat.MD,
        ".html": SourceFormat.HTML,
        ".htm": SourceFormat.HTML,
        ".png": SourceFormat.IMAGE,
        ".jpg": SourceFormat.IMAGE,
        ".jpeg": SourceFormat.IMAGE,
        ".webp": SourceFormat.IMAGE,
        ".tif": SourceFormat.IMAGE,
        ".tiff": SourceFormat.IMAGE,
    }
    LEGACY: ClassVar[dict[str, str]] = {
        ".doc": ".docx",
        ".xls": ".xlsx",
        ".ppt": ".pptx",
    }
    IMAGE_MIME: ClassVar[dict[str, str]] = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "WEBP": "image/webp",
        "TIFF": "image/tiff",
    }
    OOXML_DIR: ClassVar[dict[SourceFormat, str]] = {
        SourceFormat.DOCX: "word/",
        SourceFormat.PPTX: "ppt/",
        SourceFormat.XLSX: "xl/",
    }
    OLE_MAGIC: ClassVar[bytes] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    MAX_IMAGE_PIXELS: ClassVar[int] = 60_000_000

    def __init__(
        self,
        limits: ProcessingLimits | None = None,
        artifacts_path: Path | None = None,
        threads: int = 4,
        policy: PdfOcrPolicy | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._limits = limits or ProcessingLimits()
        self._policy = policy or PdfOcrPolicy()
        self._artifacts_path = artifacts_path
        self._threads = threads
        self._clock = clock or Clock()
        self._converter: DocumentConverter | None = None
        self._ocr_converter: DocumentConverter | None = None
        # The PDF options each converter's pipeline reads, keyed by "full-page OCR".
        self._pass_options: dict[bool, PdfPipelineOptions] = {}
        self._lock = threading.Lock()

    # Validation

    def detect(self, filename: str, data: bytes) -> SourceFormat:
        """Return the format, or raise a clear error for anything we will not ingest."""
        suffix = Path(filename).suffix.lower()
        if suffix in self.LEGACY:
            raise UnsupportedFormatError(
                f"Legacy {suffix} files are not supported. Save the file as {self.LEGACY[suffix]} "
                "(or export a PDF) and upload it again."
            )
        fmt = self.EXTENSIONS.get(suffix)
        if fmt is None:
            raise UnsupportedFormatError(f"Files of type '{suffix or filename}' are not supported.")
        if not data:
            raise EmptySourceError("The file is empty.")
        cap = self._limits.max_file_bytes
        if len(data) > cap:
            gb, mb = 1024**3, 1024**2
            label = f"{cap // gb} GB" if cap >= gb and cap % gb == 0 else f"{cap // mb} MB"
            raise SourceTooLargeError(f"The file is over the {label} limit.")
        self._check_content(fmt, data)
        return fmt

    def _check_content(self, fmt: SourceFormat, data: bytes) -> None:
        if fmt in self.OOXML_DIR:
            if data.startswith(self.OLE_MAGIC):
                raise ProtectedSourceError(
                    "The file is an encrypted or legacy Office document. Remove the password "
                    "or save it in the current format."
                )
            self._check_zip(fmt, data)
        elif fmt is SourceFormat.PDF:
            if b"%PDF-" not in data[:1024]:
                raise CorruptSourceError("The file is not a valid PDF.")
        elif fmt is SourceFormat.IMAGE:
            self._check_image(data)
        elif b"\x00" in data[:8192]:
            raise CorruptSourceError("The file looks binary, not text.")

    def _check_zip(self, fmt: SourceFormat, data: bytes) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                names = {m.filename for m in members}
        except zipfile.BadZipFile as exc:
            raise CorruptSourceError("The file is not a valid Office document.") from exc
        if len(members) > self._limits.max_archive_members:
            raise SourceTooLargeError("The document contains too many parts.")
        unpacked = sum(m.file_size for m in members)
        packed = max(sum(m.compress_size for m in members), 1)
        if (
            unpacked > self._limits.max_unpacked_bytes
            or unpacked / packed > self._limits.max_unpacked_ratio
        ):
            raise SourceTooLargeError("The document expands to an unsafe size.")
        if "[Content_Types].xml" not in names or not any(
            n.startswith(self.OOXML_DIR[fmt]) for n in names
        ):
            raise CorruptSourceError(f"The file is not a valid {fmt.value} document.")

    def _check_image(self, data: bytes) -> None:
        try:
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                kind = image.format or ""
        except Exception as exc:
            raise CorruptSourceError("The image could not be read.") from exc
        if kind not in self.IMAGE_MIME:
            raise UnsupportedFormatError(f"Images of type '{kind}' are not supported.")
        if width * height > self.MAX_IMAGE_PIXELS:
            raise SourceTooLargeError("The image has too many pixels.")

    def image_mime(self, data: bytes) -> str:
        with Image.open(io.BytesIO(data)) as image:
            return self.IMAGE_MIME.get(image.format or "", "application/octet-stream")

    # Conversion

    def convert(
        self, filename: str, data: bytes, pages: list[PageQuality] | None = None
    ) -> DoclingDocument:
        """Convert a validated, non-tabular source. Blocking: call it from a worker thread.

        For a PDF, `pages` (from `PdfPageInspector`) says which pages get full-page OCR;
        the others keep their text layer.
        """
        fmt = self.detect(filename, data)
        if fmt.is_tabular:
            raise UnsupportedFormatError("Tabular files are rendered by TabularRenderer.")
        if fmt is SourceFormat.TXT:
            return self._plain_text(filename, data)
        if fmt is SourceFormat.PDF and pages:
            return self._convert_pdf(filename, data, pages)
        # A PDF the inspector could not read may be a scan, and only the OCR converter
        # reads scans now that text-layer passes skip OCR.
        ocr = fmt is SourceFormat.PDF
        return self._run(self._stream_name(fmt, filename), data, filename, ocr=ocr)

    def convert_html(self, html: bytes, url: str) -> DoclingDocument:
        """Convert web page HTML (already cleaned by `HtmlExtractor`)."""
        return self._run("page.html", html, url)

    @staticmethod
    def ocr_runs(pages: list[PageQuality]) -> list[tuple[int, int, bool]]:
        """Consecutive page ranges that share an OCR decision: (first, last, full-page OCR)."""
        runs: list[tuple[int, int, bool]] = []
        for page in sorted(pages, key=lambda p: p.page):
            if runs and runs[-1][2] == page.needs_ocr and runs[-1][1] == page.page - 1:
                runs[-1] = (runs[-1][0], page.page, page.needs_ocr)
            else:
                runs.append((page.page, page.page, page.needs_ocr))
        return runs

    @staticmethod
    def plan_runs(pages: list[PageQuality], policy: PdfOcrPolicy) -> list[tuple[int, int, bool]]:
        """The conversion passes for a PDF. Each OCR-decision run costs a pass, so a document
        with many runs, or mostly OCR pages, gets one full-page OCR decision instead.

        "Mostly" is strictly more than `full_ocr_share`: a two-page file with one scan keeps
        its good page's text layer, which OCR could only make worse.

        Runs longer than `max_pages_per_pass` are then cut into passes of that size: the
        log shows progress, and Docling lets go of a pass's page pictures when it ends
        instead of holding them for the whole document. Measured, the extra passes cost
        well under a second each.
        """
        runs = SourceConverter.ocr_runs(pages)
        ocr_pages = sum(p.needs_ocr for p in pages)
        if len(runs) > 1 and (
            len(runs) > policy.max_ocr_runs or ocr_pages > policy.full_ocr_share * len(pages)
        ):
            runs = [(runs[0][0], runs[-1][1], True)]
        size = policy.max_pages_per_pass
        return [
            (start, min(start + size - 1, last), ocr)
            for first, last, ocr in runs
            for start in range(first, last + 1, size)
        ]

    def _convert_pdf(self, filename: str, data: bytes, pages: list[PageQuality]) -> DoclingDocument:
        if len(pages) > self._limits.max_pages:
            raise SourceTooLargeError(f"The document has more than {self._limits.max_pages} pages.")
        runs = self.plan_runs(pages, self._policy)
        # Every pass draws on the one budget for the document, sized by its page count.
        budget = ConversionBudget(self._limits, self._clock, pages=len(pages))
        if len(runs) == 1:
            return self._run("source.pdf", data, filename, ocr=runs[0][2], budget=budget)
        # Docling cannot mix OCR modes in one pass: convert each run, then join in page order.
        parts: list[DoclingDocument] = []
        for first, last, ocr in runs:
            part = self._run(
                "source.pdf", data, filename, ocr=ocr, page_range=(first, last), budget=budget
            )
            parts.append(self._keep_numbering(part, first, last))
        document = DoclingDocument.concatenate(parts)
        document.name = Path(filename).name or filename
        return document

    @staticmethod
    def _keep_numbering(part: DoclingDocument, first: int, last: int) -> DoclingDocument:
        """`concatenate` renumbers each part to follow on from the one before, so a page
        Docling dropped from a run would shift every later page. Hold the run's numbers."""
        size = next(iter(part.pages.values())).size if part.pages else Size()
        for number in range(first, last + 1):
            part.pages.setdefault(number, PageItem(page_no=number, size=size))
        return part

    def _run(
        self,
        stream_name: str,
        data: bytes,
        label: str,
        *,
        ocr: bool = False,
        page_range: tuple[int, int] | None = None,
        budget: ConversionBudget | None = None,
    ) -> DoclingDocument:
        """One Docling pass. A PDF pass gets only what is left of `budget` (a fresh one when
        not given) as Docling's own time limit, so Docling stops itself at the deadline.

        A pass Docling stopped for time is refused, never kept: pages after the cut are
        missing and the pages in flight lost their OCR and tables part-way, so keeping it
        would leave the bot quietly not knowing part of the document.
        """
        stream = DocumentStream(name=stream_name, stream=io.BytesIO(data))
        pages = page_range or (1, sys.maxsize)
        budget = budget or ConversionBudget(self._limits, self._clock)
        converter = self._get_ocr_converter() if ocr else self._get_converter()
        with self._lock:
            seconds = budget.remaining()
            if seconds <= 0:
                raise budget.exceeded()
            started = self._clock.now()
            try:
                if stream_name.endswith(".pdf"):
                    self._timed_options(converter, ocr).document_timeout = seconds
                result = converter.convert(
                    stream,
                    raises_on_error=False,
                    max_num_pages=self._limits.max_pages,
                    max_file_size=self._limits.max_file_bytes,
                    page_range=pages,
                )
            except Exception as exc:
                raise self._failure(data, exc) from exc
            took = (self._clock.now() - started).total_seconds()
        if page_range is None:
            span, count = "all", budget.pages or len(result.document.pages)
        else:
            span, count = f"{page_range[0]}-{page_range[1]}", page_range[1] - page_range[0] + 1
        # Seconds per page is what to compare between servers and documents of any length.
        log.info(
            "Docling pass: pages %s (%d), full-page OCR %s, %.1f s, %s (limit %.1f s), %s",
            span,
            count,
            "on" if ocr else "off",
            took,
            f"{took / count:.2f} s/page" if count else "no pages",
            seconds,
            "timed out" if result.has_timeout_errors() else result.status.value,
        )
        if result.has_timeout_errors():
            raise budget.exceeded()
        if result.status not in {ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS}:
            if any("max_num_pages" in e.error_message for e in result.errors):
                raise SourceTooLargeError(
                    f"The document has more than {self._limits.max_pages} pages."
                )
            raise self._failure(data, None)
        document = result.document
        document.name = Path(label).name or label
        return document

    @staticmethod
    def _failure(data: bytes, exc: Exception | None) -> Exception:
        if b"/Encrypt" in data[:200_000] or (exc and "password" in str(exc).lower()):
            return ProtectedSourceError("The file is password protected.")
        return CorruptSourceError("The file could not be converted. It may be damaged.")

    @staticmethod
    def _stream_name(fmt: SourceFormat, filename: str) -> str:
        if fmt is SourceFormat.IMAGE:
            return f"source{Path(filename).suffix.lower()}"
        return f"source.{fmt.value}"

    @staticmethod
    def _plain_text(filename: str, data: bytes) -> DoclingDocument:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        document = DoclingDocument(name=Path(filename).name)
        for paragraph in text.replace("\r\n", "\n").split("\n\n"):
            if paragraph.strip():
                document.add_text(label=DocItemLabel.PARAGRAPH, text=paragraph.strip())
        return document

    def _timed_options(self, converter: DocumentConverter, ocr: bool) -> PdfPipelineOptions:
        """The PDF options that `converter`'s pipeline reads, safe to give a new time limit.

        Docling reads `document_timeout` from its pipeline's options at the start of every
        conversion, but it also caches the pipeline under a hash of those options. Changing
        the limit on the object the format option holds would change that hash, and Docling
        would build a new pipeline (loading every model again) on each pass. So the first
        time, the pipeline is built, the format option is handed an identical copy to hash,
        and the pipeline keeps the original, which we retime before each pass.
        """
        options = self._pass_options.get(ocr)
        if options is None:
            option = converter.format_to_options[InputFormat.PDF]
            options = cast(PdfPipelineOptions, option.pipeline_options)
            converter.initialize_pipeline(InputFormat.PDF)
            option.pipeline_options = options.model_copy()
            self._pass_options[ocr] = options
        return options

    def _get_converter(self) -> DocumentConverter:
        if self._converter is None:
            self._converter = self._build_converter(full_page_ocr=False)
        return self._converter

    def _get_ocr_converter(self) -> DocumentConverter:
        if self._ocr_converter is None:
            self._ocr_converter = self._build_converter(full_page_ocr=True)
        return self._ocr_converter

    def _build_converter(self, full_page_ocr: bool) -> DocumentConverter:
        # Text-layer passes do not OCR: PdfPageInspector sends every page that needs it to
        # the full-page OCR converter. On text pages, OCR only read the words inside
        # figures and screenshots, which never reach the chunks (they only fill a figure's
        # OCR text) and cost about 40% of the pass. TableFormer stays ACCURATE: FAST saved
        # another 15% but split cell text across the wrong cells.
        pdf = PdfPipelineOptions(
            do_ocr=False,
            do_table_structure=True,
            generate_picture_images=True,
            images_scale=2.0,
            document_timeout=self._limits.document_timeout_s,
            accelerator_options=AcceleratorOptions(num_threads=self._threads, device="cpu"),
            table_structure_options=TableStructureOptions(do_cell_matching=True),
            ocr_options=RapidOcrOptions(
                backend="onnxruntime",
                mode=OcrMode.DEFAULT,
                # Docling's own check for a broken text layer backs up PdfPageInspector.
                replace_broken_text_layer=True,
            ),
            allow_external_plugins=False,
            enable_remote_services=False,
        )
        if self._artifacts_path is not None:
            pdf.artifacts_path = self._artifacts_path
        scan = pdf.model_copy(
            update={
                "do_ocr": True,
                "ocr_options": RapidOcrOptions(backend="onnxruntime", mode=OcrMode.FULL_PAGE),
            }
        )
        # Boilerplate is removed before conversion (HtmlExtractor), so nothing before the
        # first heading is furniture, and nothing is ever fetched from the network.
        html = HTMLBackendOptions(
            infer_furniture=False,
            fetch_images=False,
            enable_remote_fetch=False,
            enable_local_fetch=False,
        )
        # Images get their own copy: the PDF options are retimed per pass (`_timed_options`),
        # and that must never change the options an image conversion is cached under.
        return DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=scan if full_page_ocr else pdf),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=scan.model_copy()),
                InputFormat.HTML: HTMLFormatOption(backend_options=html),
            }
        )
