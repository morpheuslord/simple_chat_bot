"""Files under MEDIA_DIR: reading uploads, saving extracted images, removing old ones."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import ClassVar

from scb_worker.processing.errors import CorruptSourceError


class MediaStore:
    """All file access is confined to one root directory."""

    EXTENSIONS: ClassVar[dict[str, str]] = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/tiff": ".tiff",
    }

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def read(self, relative_path: str) -> bytes:
        """Read a stored upload. Paths that leave the root are refused."""
        path = self._resolve(relative_path)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise CorruptSourceError("The uploaded file could not be found on disk.") from exc

    def save_image(self, bot_id: str, data: bytes, mime: str) -> tuple[str, str]:
        """Write image bytes named by their hash. Returns (relative path, sha256)."""
        digest = hashlib.sha256(data).hexdigest()
        relative = f"knowledge/{bot_id}/{digest}{self.EXTENSIONS.get(mime, '.bin')}"
        path = self._resolve(relative)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".part")
            temporary.write_bytes(data)
            temporary.replace(path)
        return relative, digest

    def delete(self, relative_path: str) -> None:
        """Remove a file if it is there. Never raises for a missing or bad path."""
        try:
            self._resolve(relative_path).unlink(missing_ok=True)
        except (OSError, CorruptSourceError):
            pass

    def _resolve(self, relative_path: str) -> Path:
        path = (self._root / relative_path).resolve()
        if not path.is_relative_to(self._root):
            raise CorruptSourceError("The stored file path is not allowed.")
        return path
