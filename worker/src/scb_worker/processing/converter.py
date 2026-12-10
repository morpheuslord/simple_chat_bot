"""Source validation and Docling conversion (CPU only, RapidOCR for scans and images)."""

from __future__ import annotations

import io
import threading
import zipfile
from enum import StrEnum
from pathlib import Path
from typing import ClassVar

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
from docling_core.types.doc import DocItemLabel, DoclingDocument
from docling_core.types.io import DocumentStream
from PIL import Image

from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
    SourceTooLargeError,
    UnsupportedFormatError,
)
from scb_worker.processing.limits import ProcessingLimits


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
    ) -> None:
        self._limits = limits or ProcessingLimits()
        self._artifacts_path = artifacts_path
        self._threads = threads
        self._converter: DocumentConverter | None = None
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

    def convert(self, filename: str, data: bytes) -> DoclingDocument:
        """Convert a validated, non-tabular source. Blocking: call it from a worker thread."""
        fmt = self.detect(filename, data)
        if fmt.is_tabular:
            raise UnsupportedFormatError("Tabular files are rendered by TabularRenderer.")
        if fmt is SourceFormat.TXT:
            return self._plain_text(filename, data)
        return self._run(self._stream_name(fmt, filename), data, filename)

    def convert_html(self, html: bytes, url: str) -> DoclingDocument:
        """Convert fetched web page HTML."""
        return self._run("page.html", html, url)

    def _run(self, stream_name: str, data: bytes, label: str) -> DoclingDocument:
        stream = DocumentStream(name=stream_name, stream=io.BytesIO(data))
        try:
            with self._lock:
                result = self._get_converter().convert(
                    stream,
                    raises_on_error=False,
                    max_num_pages=self._limits.max_pages,
                    max_file_size=self._limits.max_file_bytes,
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
            self._converter = self._build_converter()
        return self._converter

    def _build_converter(self) -> DocumentConverter:
        pdf = PdfPipelineOptions(
            do_ocr=True,
            do_table_structure=True,
            generate_picture_images=True,
            images_scale=2.0,
            document_timeout=self._limits.document_timeout_s,
            accelerator_options=AcceleratorOptions(num_threads=self._threads, device="cpu"),
            table_structure_options=TableStructureOptions(do_cell_matching=True),
            ocr_options=RapidOcrOptions(backend="onnxruntime", mode=OcrMode.DEFAULT),
            allow_external_plugins=False,
            enable_remote_services=False,
        )
        if self._artifacts_path is not None:
            pdf.artifacts_path = self._artifacts_path
        scan = pdf.model_copy(
            update={"ocr_options": RapidOcrOptions(backend="onnxruntime", mode=OcrMode.FULL_PAGE)}
        )
        return DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pdf),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=scan),
                InputFormat.HTML: HTMLFormatOption(),
            }
        )
