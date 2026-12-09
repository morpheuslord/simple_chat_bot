"""ASGI middleware shared by every public response."""

from __future__ import annotations

import secrets

from scb_api.security.headers import ContentSecurityPolicy
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BodyTooLarge(Exception):
    """The request body went over the configured limit."""


class RequestIdMiddleware:
    """Gives every request a fresh random id (never trusted from the caller)."""

    HEADER = "x-request-id"

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = secrets.token_urlsafe(12)
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[self.HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_id)


class SecurityHeadersMiddleware:
    """Adds the fixed security headers, and a deny-all CSP unless a route set one."""

    def __init__(self, app: ASGIApp, csp: ContentSecurityPolicy | None = None) -> None:
        self.app = app
        self._csp = csp or ContentSecurityPolicy()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["strict-transport-security"] = "max-age=63072000; includeSubDomains"
                headers["x-content-type-options"] = "nosniff"
                headers["referrer-policy"] = "strict-origin-when-cross-origin"
                headers["cross-origin-opener-policy"] = "same-origin"
                headers["permissions-policy"] = "camera=(), microphone=(), geolocation=()"
                if "content-security-policy" not in headers:
                    headers["content-security-policy"] = self._csp.default()
                    headers["x-frame-options"] = "DENY"
                if "cross-origin-resource-policy" not in headers:
                    headers["cross-origin-resource-policy"] = "same-origin"
                if "cache-control" not in headers:
                    headers["cache-control"] = "no-store"
                if "server" in headers:
                    del headers["server"]
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodySizeLimitMiddleware:
    """Stops reading a request body once it passes ``max_bytes``.

    The error is raised from inside the route's own body read, so the
    route's exception handling can log and score it like any other
    protocol violation.
    """

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self._max = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = self._declared_length(scope)
        seen = 0

        async def limited_receive() -> Message:
            nonlocal seen
            if declared is not None and declared > self._max:
                raise BodyTooLarge("declared length over the limit")
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self._max:
                    raise BodyTooLarge("streamed body over the limit")
            return message

        await self.app(scope, limited_receive, send)

    @staticmethod
    def _declared_length(scope: Scope) -> int | None:
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    return int(value)
                except ValueError:
                    return BodySizeLimitMiddleware._ABSURD
        return None

    _ABSURD = 1 << 62
