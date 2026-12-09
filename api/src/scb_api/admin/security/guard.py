"""Request guards: who is calling, and is the call allowed."""

from __future__ import annotations

import hmac
from ipaddress import ip_address
from urllib.parse import urlsplit

from fastapi import Request

from ..config import AdminConfig
from ..errors import CsrfFailed, Unauthenticated
from ..ports import AdminRecord
from .cookies import CookiePolicy
from .sessions import PendingLogin, SessionManager

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class ClientIp:
    """Finds the caller's address, using a trusted proxy header when configured."""

    def __init__(self, config: AdminConfig) -> None:
        self._header = config.client_ip_header

    def of(self, request: Request) -> str | None:
        """A valid IP address string, or None when the caller's address is unknown."""
        candidates = []
        if self._header:
            candidates.append(request.headers.get(self._header, "").split(",")[0].strip())
        if request.client:
            candidates.append(request.client.host)
        for value in candidates:
            try:
                return str(ip_address(value))
            except ValueError:
                continue
        return None


class AuthGuard:
    """FastAPI dependencies for authentication and CSRF.

    `require_admin` and `require_pending` store which cookie token the request
    used; `csrf_protect` then checks the CSRF token bound to that same token.
    """

    def __init__(self, cookies: CookiePolicy, sessions: SessionManager) -> None:
        self._cookies = cookies
        self._sessions = sessions

    async def require_admin(self, request: Request) -> AdminRecord:
        token = request.cookies.get(self._cookies.names(request).session)
        if not token:
            raise Unauthenticated()
        admin = await self._sessions.resolve(token)
        request.state.admin = admin
        request.state.csrf_source = ("session", token)
        return admin

    async def require_pending(self, request: Request) -> PendingLogin:
        token = request.cookies.get(self._cookies.names(request).pending)
        pending = await self._sessions.load_pending(token) if token else None
        if token is None or pending is None:
            raise Unauthenticated()
        request.state.pending_token = token
        request.state.pending = pending
        request.state.csrf_source = ("pending", token)
        return pending

    async def csrf_protect(self, request: Request) -> None:
        if request.method in SAFE_METHODS:
            return
        source = getattr(request.state, "csrf_source", None)
        if source is None:
            raise CsrfFailed()
        self._check_origin(request)
        header = request.headers.get("x-csrf-token", "")
        cookie = request.cookies.get(self._cookies.names(request).csrf, "")
        expected = self._sessions.csrf_for(source[1], source[0])
        if not (header and cookie):
            raise CsrfFailed()
        if not (hmac.compare_digest(header, cookie) and hmac.compare_digest(header, expected)):
            raise CsrfFailed()

    @staticmethod
    def _check_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is None:
            return
        allowed = {
            request.headers.get("host", ""),
            request.headers.get("x-forwarded-host", ""),
        } - {""}
        if urlsplit(origin).netloc not in allowed:
            raise CsrfFailed()
