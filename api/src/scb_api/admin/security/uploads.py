"""Upload limits, type checks and signature sniffing."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

from fastapi import UploadFile

from ..errors import BadRequest, PayloadTooLarge, UnsupportedMedia

MB = 1024 * 1024
_CHUNK = 64 * 1024
_ZIP_MAX_ENTRIES = 10_000
_ZIP_MAX_UNPACKED = 500 * MB
_ZIP_MAX_RATIO = 200
_BINARY_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"#!",
    b"\xca\xfe\xba\xbe",
    b"\xcf\xfa\xed\xfe",
    b"%PDF-",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"PK\x03\x04",
    b"RIFF",
    b"II*\x00",
    b"MM\x00*",
)

_OOXML_MAIN_PART = {
    "docx": "word/document.xml",
    "pptx": "ppt/presentation.xml",
    "xlsx": "xl/workbook.xml",
}
_TEXT_TYPES = {"txt", "md", "csv", "html", "htm"}


@dataclass(frozen=True)
class UploadPolicy:
    """What one kind of upload may be."""

    name: str
    max_bytes: int
    mime_by_ext: dict[str, str]


KNOWLEDGE_POLICY = UploadPolicy(
    "knowledge",
    25 * MB,
    {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "csv": "text/csv",
        "txt": "text/plain",
        "md": "text/markdown",
        "html": "text/html",
        "htm": "text/html",
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    },
)
MEDIA_POLICY = UploadPolicy(
    "media",
    1 * MB,
    {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"},
)
MAX_FILES_PER_REQUEST = 10
MAX_REQUEST_BYTES = MAX_FILES_PER_REQUEST * KNOWLEDGE_POLICY.max_bytes + MB


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    ext: str
    mime: str
    data: bytes


class UploadValidator:
    """Reads an upload within its size cap and checks the content matches the extension."""

    async def read(self, upload: UploadFile, policy: UploadPolicy) -> ValidatedUpload:
        name = self._clean_name(upload.filename or "")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in policy.mime_by_ext:
            raise UnsupportedMedia("This file type is not allowed.")
        data = await self._read_limited(upload, policy.max_bytes)
        if not data:
            raise BadRequest("The file is empty.")
        if not self._signature_matches(ext, data):
            raise UnsupportedMedia("The file content does not match its type.")
        return ValidatedUpload(name, ext, policy.mime_by_ext[ext], data)

    @staticmethod
    def _clean_name(raw: str) -> str:
        base = re.split(r"[\\/]", raw)[-1]
        base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
        return base[:200]

    @staticmethod
    async def _read_limited(upload: UploadFile, limit: int) -> bytes:
        buf = bytearray()
        while chunk := await upload.read(_CHUNK):
            buf.extend(chunk)
            if len(buf) > limit:
                raise PayloadTooLarge(f"Files may be at most {limit // MB} MB.")
        return bytes(buf)

    def _signature_matches(self, ext: str, data: bytes) -> bool:
        if ext == "pdf":
            return b"%PDF-" in data[:1024]
        if ext == "png":
            return data.startswith(b"\x89PNG\r\n\x1a\n")
        if ext in ("jpg", "jpeg"):
            return data.startswith(b"\xff\xd8\xff")
        if ext == "webp":
            return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        if ext in ("tif", "tiff"):
            return data[:4] in (b"II*\x00", b"MM\x00*")
        if ext in _OOXML_MAIN_PART:
            return self._is_ooxml(ext, data)
        if ext in _TEXT_TYPES:
            return self._is_text(data)
        return False

    @staticmethod
    def _is_ooxml(ext: str, data: bytes) -> bool:
        if not zipfile.is_zipfile(io.BytesIO(data)):
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                infos = zf.infolist()
                if len(infos) > _ZIP_MAX_ENTRIES:
                    return False
                unpacked = sum(i.file_size for i in infos)
                if unpacked > _ZIP_MAX_UNPACKED or unpacked > len(data) * _ZIP_MAX_RATIO:
                    return False
                names = {i.filename for i in infos}
        except (zipfile.BadZipFile, ValueError):
            return False
        return "[Content_Types].xml" in names and _OOXML_MAIN_PART[ext] in names

    @staticmethod
    def _is_text(data: bytes) -> bool:
        if data.startswith(_BINARY_PREFIXES) or b"\x00" in data:
            return False
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
        return True
