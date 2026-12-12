"""Request guards: who is calling, and is the call allowed."""

from __future__ import annotations

import hmac
from typing import ClassVar
from urllib.parse import urlsplit

from fastapi import Request
from scb_core.db.enums import AccessLevel, AdminArea

from ..errors import CsrfFailed, MissingAccess, Unauthenticated
from ..ports import AdminRecord
from .access import AccessPolicy
from .client import ClientIp as ClientIp  # re-exported: routes and tests import it from here
from .cookies import CookiePolicy
from .remote import RemoteAccessView
from .sessions import PendingLogin, SessionManager

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class AccessRequirement:
    """What one route needs: an area and a level. Used as a FastAPI dependency.

    It runs after `AuthGuard.require_admin` (the protected router lists that
    first) and reads the admin it stored. With no admin on the request it
    refuses, so a wiring mistake locks a route instead of opening it. An area
    of None marks the caller's own-account routes, which every user may use.
    """

    def __init__(self, area: AdminArea | None, level: AccessLevel) -> None:
        self.area = area
        self.level = level

    async def __call__(self, request: Request) -> None:
        admin: AdminRecord | None = getattr(request.state, "admin", None)
        if admin is None or not admin.is_active:
            raise Unauthenticated()
        if self.area is not None and not AccessPolicy.allows(admin, self.area, self.level):
            raise MissingAccess(self.area.value, self.level.value)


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

    _DEFAULT_PORTS: ClassVar[dict[str, int]] = {"http": 80, "https": 443}
    _ALLOWED_FETCH_SITES: ClassVar[frozenset[str]] = frozenset({"same-origin", "none"})

    @classmethod
    def _check_origin(cls, request: Request) -> None:
        """Refuse a request whose browser says it came from another site.

        `Origin: null` or no Origin at all proves nothing either way (browsers
        send `null` for same-origin posts under a strict referrer policy), so
        those fall through to the CSRF token check. An Origin that is present
        must name the host the request was sent to, port included, or be the
        configured console domain on https. On the console route it must be https.
        """
        site = request.headers.get("sec-fetch-site")
        if site is not None and site.lower() not in cls._ALLOWED_FETCH_SITES:
            raise CsrfFailed()
        origin = request.headers.get("origin")
        if origin is None or origin.strip().lower() == "null":
            return
        scheme, _, netloc = origin.strip().partition("://")
        # The console is only ever reached over https, through the tunnel.
        if getattr(request.state, "console_route", False) and scheme.lower() != "https":
            raise CsrfFailed()
        default_port = cls._DEFAULT_PORTS.get(scheme.lower())
        claimed = cls._host_and_port(netloc, default_port)
        if default_port is None or claimed[0] is None:
            raise CsrfFailed()
        for header in ("host", "x-forwarded-host"):
            host = request.headers.get(header, "").split(",")[0].strip()
            if host and cls._host_and_port(host, default_port) == claimed:
                return
        # The console domain is ours too (served only over https through the tunnel).
        remote: RemoteAccessView | None = getattr(request.state, "remote_access", None)
        if scheme.lower() == "https" and claimed[1] == 443 and remote is not None:
            if remote.is_console_host(claimed[0]):
                return
        raise CsrfFailed()

    @staticmethod
    def _host_and_port(netloc: str, default_port: int | None) -> tuple[str | None, int | None]:
        """Split `host[:port]`; a missing port means the default port of the Origin's scheme."""
        try:
            parts = urlsplit(f"//{netloc}")
            if parts.path or parts.query or parts.fragment or parts.username is not None:
                return None, None
            return parts.hostname, parts.port or default_port
        except ValueError:
            return None, None
