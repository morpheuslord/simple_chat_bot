"""Shared base for route groups."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar

from fastapi import APIRouter, Depends, Response
from scb_core.db.enums import AccessLevel, AdminArea

from ..security.audit import AuditRecorder
from ..security.guard import SAFE_METHODS, AccessRequirement

_IMAGE_MIMES = {"image/png", "image/jpeg", "image/webp", "image/tiff"}


class AccessRouter(APIRouter):
    """An APIRouter that gives every route an `AccessRequirement`.

    The area is the route group's. The level is `view` for reads and `edit`
    for anything that changes state; a route can pass `area=` or `level=`
    when that rule does not fit (a POST that only calculates, say).
    """

    def __init__(self, area: AdminArea | None) -> None:
        super().__init__()
        self.area = area

    def add_api_route(
        self,
        path: str,
        endpoint: Callable[..., Any],
        *,
        area: AdminArea | None = None,
        level: AccessLevel | None = None,
        **kwargs: Any,
    ) -> None:
        methods = set(kwargs.get("methods") or {"GET"})
        needed = level or (AccessLevel.VIEW if methods <= SAFE_METHODS else AccessLevel.EDIT)
        requirement = AccessRequirement(area or self.area, needed)
        dependencies = [*(kwargs.pop("dependencies", None) or ()), Depends(requirement)]
        super().add_api_route(path, endpoint, dependencies=dependencies, **kwargs)


class RouteGroup:
    """One area of the API. Subclasses add their routes to `self.router`.

    Each subclass must say which dashboard area it belongs to; `None` is only
    for the caller's own account (sign-in state, password, logout).
    """

    area: ClassVar[AdminArea | None]

    def __init__(self, audit: AuditRecorder) -> None:
        self._audit = audit
        self.router = AccessRouter(self.area)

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
