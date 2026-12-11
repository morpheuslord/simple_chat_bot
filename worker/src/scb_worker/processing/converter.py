"""Source validation and Docling conversion (CPU only, RapidOCR for scans and images)."""

from __future__ import annotations

import io
import sys
import threading
import time
import zipfile
from enum import StrEnum
from pathlib import Path
from typing import ClassVar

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

from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
    SourceTooLargeError,
    UnsupportedFormatError,
)
from scb_worker.processing.limits import PdfOcrPolicy, ProcessingLimits
from scb_worker.processing.pdf import PageQuality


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
    ) -> None:
        self._limits = limits or ProcessingLimits()
        self._policy = policy or PdfOcrPolicy()
        self._artifacts_path = artifacts_path
        self._threads = threads
        self._converter: DocumentConverter | None = None
        self._ocr_converter: DocumentConverter | None = None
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
        return self._run(self._stream_name(fmt, filename), data, filename)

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
        """The conversion passes for a PDF. Each pass reparses the whole file, so a document
        with many runs, or mostly OCR pages, gets one full-page OCR pass instead.

        "Mostly" is strictly more than `full_ocr_share`: a two-page file with one scan keeps
        its good page's text layer, which OCR could only make worse.
        """
        runs = SourceConverter.ocr_runs(pages)
        if len(runs) <= 1:
            return runs
        ocr_pages = sum(p.needs_ocr for p in pages)
        if len(runs) > policy.max_ocr_runs or ocr_pages > policy.full_ocr_share * len(pages):
            return [(runs[0][0], runs[-1][1], True)]
        return runs

    def _convert_pdf(self, filename: str, data: bytes, pages: list[PageQuality]) -> DoclingDocument:
        if len(pages) > self._limits.max_pages:
            raise SourceTooLargeError(f"The document has more than {self._limits.max_pages} pages.")
        runs = self.plan_runs(pages, self._policy)
        if len(runs) == 1:
            return self._run("source.pdf", data, filename, ocr=runs[0][2])
        # Docling cannot mix OCR modes in one pass: convert each run, then join in page order.
        # All runs share the one document budget.
        deadline = time.monotonic() + self._limits.document_timeout_s
        parts: list[DoclingDocument] = []
        for first, last, ocr in runs:
            if time.monotonic() >= deadline:
                raise SourceTooLargeError("The document took too long to convert.")
            part = self._run("source.pdf", data, filename, ocr=ocr, page_range=(first, last))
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
    ) -> DoclingDocument:
        stream = DocumentStream(name=stream_name, stream=io.BytesIO(data))
        pages = page_range or (1, sys.maxsize)
        converter = self._get_ocr_converter() if ocr else self._get_converter()
        try:
            with self._lock:
                result = converter.convert(
                    stream,
                    raises_on_error=False,
                    max_num_pages=self._limits.max_pages,
                    max_file_size=self._limits.max_file_bytes,
                    page_range=pages,
                )
        except Exception as exc:
            raise self._failure(data, exc) from exc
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

    def _get_converter(self) -> DocumentConverter:
        if self._converter is None:
            self._converter = self._build_converter(full_page_ocr=False)
        return self._converter

    def _get_ocr_converter(self) -> DocumentConverter:
        if self._ocr_converter is None:
            self._ocr_converter = self._build_converter(full_page_ocr=True)
        return self._ocr_converter

    def _build_converter(self, full_page_ocr: bool) -> DocumentConverter:
        pdf = PdfPipelineOptions(
            do_ocr=True,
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
            update={"ocr_options": RapidOcrOptions(backend="onnxruntime", mode=OcrMode.FULL_PAGE)}
        )
        # Boilerplate is removed before conversion (HtmlExtractor), so nothing before the
        # first heading is furniture, and nothing is ever fetched from the network.
        html = HTMLBackendOptions(
            infer_furniture=False,
            fetch_images=False,
            enable_remote_fetch=False,
            enable_local_fetch=False,
        )
        return DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=scan if full_page_ocr else pdf),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=scan),
                InputFormat.HTML: HTMLFormatOption(backend_options=html),
            }
        )
