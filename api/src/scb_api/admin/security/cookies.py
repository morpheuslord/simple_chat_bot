"""Cookie names and flags, chosen per request transport."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

from ..config import AdminConfig

log = logging.getLogger(__name__)

CookieKind = Literal["session", "pending", "csrf"]
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


@dataclass(frozen=True)
class CookieNames:
    session: str
    pending: str
    csrf: str


class CookiePolicy:
    """Uses `__Host-` + Secure cookies on secure transport, plain ones on a LAN http bind."""

    def __init__(self, config: AdminConfig) -> None:
        self._config = config
        self._warned = False

    def is_secure(self, request: Request) -> bool:
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if request.url.scheme == "https" or proto == "https":
            return True
        if self._config.cloudflare_access_enabled:
            return True
        host = (request.url.hostname or "").lower()
        return host in _LOCAL_HOSTS

    def insecure_transport(self, request: Request) -> bool:
        insecure = not self.is_secure(request)
        if insecure and not self._warned:
            self._warned = True
            log.warning("admin served over plain http; cookies are not Secure")
        return insecure

    def names(self, request: Request) -> CookieNames:
        prefix = "__Host-" if self.is_secure(request) else ""
        return CookieNames(
            session=f"{prefix}scb_session", pending=f"{prefix}scb_pending", csrf=f"{prefix}scb_csrf"
        )

    def set(
        self, response: Response, request: Request, kind: CookieKind, value: str, max_age: int
    ) -> None:
        names = self.names(request)
        response.set_cookie(
            getattr(names, kind),
            value,
            max_age=max_age,
            path="/",
            secure=self.is_secure(request),
            httponly=kind != "csrf",
            samesite="strict",
        )

    def clear(self, response: Response, request: Request, *kinds: CookieKind) -> None:
        names = self.names(request)
        for kind in kinds:
            response.delete_cookie(
                getattr(names, kind),
                path="/",
                secure=self.is_secure(request),
                httponly=kind != "csrf",
                samesite="strict",
            )
