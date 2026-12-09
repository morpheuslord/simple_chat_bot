"""Shared base for route groups."""

from __future__ import annotations

from fastapi import APIRouter, Response

from ..security.audit import AuditRecorder

_IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/tiff"}


class RouteGroup:
    """One area of the API. Subclasses add their routes to `self.router`."""

    def __init__(self, audit: AuditRecorder) -> None:
        self._audit = audit
        self.router = APIRouter()

    @staticmethod
    def image_response(data: bytes, mime: str) -> Response:
        """Image bytes, never sniffed or rendered as anything else."""
        safe = mime if mime in _IMAGE_MIMES else "application/octet-stream"
        return Response(
            data,
            media_type=safe,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Cache-Control": "private, max-age=300",
            },
        )
