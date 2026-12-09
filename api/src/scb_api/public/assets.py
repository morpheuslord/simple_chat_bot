"""Static files: the loader script and the widget bundle."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import ClassVar

from fastapi import APIRouter
from fastapi.responses import Response


class StaticAssetController:
    """Serves a fixed allow-list of files from the package's static folder.

    ``/loader.js`` is embedded by other sites, so it may be loaded
    cross-origin and is cached briefly. Widget files are referenced with a
    content-hash query string, so they can be cached for a long time.
    """

    _WIDGET_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}\.(js|css|map)$")
    _TYPES: ClassVar[dict[str, str]] = {
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".map": "application/json",
    }

    def __init__(self, static_dir: Path) -> None:
        self._root = static_dir.resolve()
        self.router = APIRouter()
        self.router.add_api_route("/loader.js", self.loader, methods=["GET"])
        self.router.add_api_route("/static/widget/{name}", self.widget, methods=["GET"])

    def version(self) -> str:
        """Short hash of the widget bundle, used to bust caches on upgrade."""
        digest = hashlib.sha256()
        for name in ("widget.js", "widget.css"):
            path = self._root / "widget" / name
            if path.is_file():
                digest.update(path.read_bytes())
        return digest.hexdigest()[:12]

    async def loader(self) -> Response:
        return self._file(
            self._root / "loader.js",
            {
                "Cache-Control": "public, max-age=300",
                "Cross-Origin-Resource-Policy": "cross-origin",
            },
        )

    async def widget(self, name: str) -> Response:
        if not self._WIDGET_NAME.match(name):
            return Response(status_code=404)
        return self._file(
            self._root / "widget" / name,
            {"Cache-Control": "public, max-age=31536000, immutable"},
        )

    def _file(self, path: Path, headers: dict[str, str]) -> Response:
        resolved = path.resolve()
        if not resolved.is_relative_to(self._root) or not resolved.is_file():
            return Response(status_code=404)
        return Response(
            resolved.read_bytes(),
            media_type=self._TYPES.get(resolved.suffix, "application/octet-stream"),
            headers=headers,
        )
