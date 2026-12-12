"""Cookie names and flags, chosen per request transport."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

from ..config import AdminConfig
from .client import ClientIp
from .remote import RemoteAccessView

log = logging.getLogger(__name__)

CookieKind = Literal["session", "pending", "csrf"]
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


@dataclass(frozen=True)
class CookieNames:
    session: str
    pending: str
    csrf: str


class CookiePolicy:
    """Uses `__Host-` + Secure cookies on secure transport, plain ones on a LAN http bind.

    A request counts as secure when it reached us over https, when a trusted
    proxy (the dashboard's nginx) says the browser used https, when it was
    sent to the console domain (only ever served over https, through the
    tunnel), when Cloudflare Access is set in the environment (everything then
    comes through Cloudflare), or when it is for localhost.
    """

    def __init__(self, config: AdminConfig, client_ip: ClientIp | None = None) -> None:
        self._config = config
        self._client_ip = client_ip or ClientIp(config)
        self._warned = False

    def is_secure(self, request: Request) -> bool:
        if request.url.scheme == "https":
            return True
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if proto == "https" and self._client_ip.from_trusted_proxy(request):
            return True
        host = (request.url.hostname or "").lower()
        remote: RemoteAccessView | None = getattr(request.state, "remote_access", None)
        if remote is not None and remote.is_console_host(host):
            return True
        if self._config.cloudflare_access_enabled:
            return True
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
