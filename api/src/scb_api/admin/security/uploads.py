"""Upload limits, type checks and signature sniffing.

Uploads are streamed to a staging folder on the media disk, never held in
memory whole, so a 1 GB knowledge file costs disk space rather than RAM.
"""

from __future__ import annotations

import asyncio
import codecs
import hashlib
import re
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from fastapi import UploadFile

from ..errors import BadRequest, PayloadTooLarge, UnsupportedMedia

MB = 1024 * 1024
GB = 1024 * MB
_CHUNK = 1 * MB
_HEAD = 8 * 1024
_ZIP_MAX_ENTRIES = 10_000
_ZIP_MAX_UNPACKED = 2 * GB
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

    @property
    def size_label(self) -> str:
        """The cap as people say it: "1 GB", "1 MB", "512 KB"."""
        if self.max_bytes >= GB and self.max_bytes % GB == 0:
            return f"{self.max_bytes // GB} GB"
        if self.max_bytes >= MB:
            return f"{self.max_bytes // MB} MB"
        if self.max_bytes >= 1024:
            return f"{self.max_bytes // 1024} KB"
        return f"{self.max_bytes} bytes"


KNOWLEDGE_POLICY = UploadPolicy(
    "knowledge",
    1 * GB,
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
# All files in one request together, plus room for the multipart framing. The
# dashboard sends one file per request, so each file can use the full 1 GB.
MAX_REQUEST_BYTES = KNOWLEDGE_POLICY.max_bytes + MB


@dataclass(frozen=True)
class ValidatedUpload:
    """A checked upload, staged on the media disk until it is moved or dropped."""

    filename: str
    ext: str
    mime: str
    path: Path
    size: int
    sha256: str

    async def read(self) -> bytes:
        """The whole file. Only for small uploads such as logos."""
        return await asyncio.to_thread(self.path.read_bytes)


class UploadValidator:
    """Streams an upload to a staging file within its size cap, then checks the
    content matches the extension. The staging folder sits under MEDIA_DIR so a
    checked file can be renamed into place instead of copied."""

    # A hidden folder under MEDIA_DIR: same disk as the final files, so moving
    # a checked upload into place is a rename.
    STAGING_DIR = ".staging"

    def __init__(self, staging: Path) -> None:
        self._staging = staging

    def prepare(self) -> None:
        """Creates the staging folder.

        Starlette spools large multipart files through ``tempfile`` before the
        route sees them, and /tmp is RAM-backed in compose. Compose points
        TMPDIR at this folder for api-admin so those spools land on disk. This
        method never changes the process-wide temp dir itself: that is global
        state, and other code (and tests) must keep their own temp folder.
        """
        self._staging.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def stage(
        self, upload: UploadFile, policy: UploadPolicy
    ) -> AsyncIterator[ValidatedUpload]:
        """Yields the checked upload; its staged file is removed on the way out
        unless the caller moved it somewhere else first."""
        name = self._clean_name(upload.filename or "")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in policy.mime_by_ext:
            raise UnsupportedMedia("This file type is not allowed.")
        path = self._staging / f"{uuid4().hex}.part"
        try:
            size, digest, head = await self._copy_limited(upload, path, policy)
            if size == 0:
                raise BadRequest("The file is empty.")
            if not await asyncio.to_thread(self._signature_matches, ext, path, head, size):
                raise UnsupportedMedia("The file content does not match its type.")
            yield ValidatedUpload(name, ext, policy.mime_by_ext[ext], path, size, digest)
        finally:
            await asyncio.to_thread(path.unlink, True)

    @staticmethod
    def _clean_name(raw: str) -> str:
        base = re.split(r"[\\/]", raw)[-1]
        base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
        return base[:200]

    async def _copy_limited(
        self, upload: UploadFile, path: Path, policy: UploadPolicy
    ) -> tuple[int, str, bytes]:
        """Copies the upload to ``path`` in chunks, hashing as it goes.
        Returns the size, the sha256 and the first few KB for sniffing."""
        await asyncio.to_thread(self._staging.mkdir, parents=True, exist_ok=True)
        digest = hashlib.sha256()
        head = bytearray()
        size = 0
        out: BinaryIO = await asyncio.to_thread(path.open, "xb")
        try:
            while chunk := await upload.read(_CHUNK):
                size += len(chunk)
                if size > policy.max_bytes:
                    raise PayloadTooLarge(f"Files may be at most {policy.size_label}.")
                if len(head) < _HEAD:
                    head.extend(chunk[: _HEAD - len(head)])
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)
        return size, digest.hexdigest(), bytes(head)

    def _signature_matches(self, ext: str, path: Path, head: bytes, size: int) -> bool:
        if ext == "pdf":
            return b"%PDF-" in head[:1024]
        if ext == "png":
            return head.startswith(b"\x89PNG\r\n\x1a\n")
        if ext in ("jpg", "jpeg"):
            return head.startswith(b"\xff\xd8\xff")
        if ext == "webp":
            return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
        if ext in ("tif", "tiff"):
            return head[:4] in (b"II*\x00", b"MM\x00*")
        if ext in _OOXML_MAIN_PART:
            return self._is_ooxml(ext, path, size)
        if ext in _TEXT_TYPES:
            return self._is_text(path, head)
        return False

    @staticmethod
    def _is_ooxml(ext: str, path: Path, size: int) -> bool:
        # ZipFile only reads the central directory, so this stays cheap at 1 GB.
        if not zipfile.is_zipfile(path):
            return False
        try:
            with zipfile.ZipFile(path) as zf:
                infos = zf.infolist()
                if len(infos) > _ZIP_MAX_ENTRIES:
                    return False
                unpacked = sum(i.file_size for i in infos)
                if unpacked > _ZIP_MAX_UNPACKED or unpacked > size * _ZIP_MAX_RATIO:
                    return False
                names = {i.filename for i in infos}
        except (zipfile.BadZipFile, ValueError):
            return False
        return "[Content_Types].xml" in names and _OOXML_MAIN_PART[ext] in names

    @staticmethod
    def _is_text(path: Path, head: bytes) -> bool:
        """UTF-8 without NUL bytes, read a chunk at a time so a character split
        across two chunks is still valid."""
        if head.startswith(_BINARY_PREFIXES):
            return False
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        try:
            with path.open("rb") as source:
                while chunk := source.read(_CHUNK):
                    if b"\x00" in chunk:
                        return False
                    decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return False
        return True
