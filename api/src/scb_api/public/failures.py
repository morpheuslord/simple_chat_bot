"""Turning an unexpected exception into a clear, coarse public error.

Nothing about the failure reaches the caller beyond its error code and the
request id; the full traceback goes to the log under the same id.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx
from redis import exceptions as redis_errors
from sqlalchemy import exc as sql_errors
from starlette.requests import Request

if TYPE_CHECKING:
    from scb_api.public.gateway import PublicGateway
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PublicFailure:
    """What the caller is told about a failure we did not plan for."""

    error: str
    status: int
    retry_after_s: int | None = None


class FailureClassifier:
    """Sorts an exception into one of a few public failures.

    * an upstream HTTP service (Turnstile, a model provider) timed out: 504
      ``upstream_timeout``;
    * an upstream HTTP service failed or answered badly: 502 ``upstream_error``;
    * our own Redis or Postgres is unreachable or slow: 503 ``unavailable``
      with a short Retry-After;
    * anything else: 503 ``unavailable``, the code the widget already knows.
    """

    UPSTREAM_TIMEOUT = PublicFailure("upstream_timeout", 504, 10)
    UPSTREAM_ERROR = PublicFailure("upstream_error", 502, 10)
    DEPENDENCY_DOWN = PublicFailure("unavailable", 503, 5)
    INTERNAL = PublicFailure("unavailable", 503)

    _DEPENDENCY_ERRORS: tuple[type[BaseException], ...] = (
        redis_errors.ConnectionError,
        redis_errors.TimeoutError,
        redis_errors.BusyLoadingError,
        sql_errors.OperationalError,
        sql_errors.InterfaceError,
        sql_errors.TimeoutError,
        ConnectionError,
    )

    def classify(self, exc: BaseException) -> PublicFailure:
        if isinstance(exc, httpx.TimeoutException):
            return self.UPSTREAM_TIMEOUT
        if isinstance(exc, httpx.HTTPError):
            return self.UPSTREAM_ERROR
        if isinstance(exc, self._DEPENDENCY_ERRORS):
            return self.DEPENDENCY_DOWN
        if isinstance(exc, TimeoutError):
            return self.UPSTREAM_TIMEOUT
        return self.INTERNAL


class CrashGuardMiddleware:
    """Catches what no route or handler dealt with and answers in JSON.

    It sits inside the request-id and security-header middleware, so a crash
    response carries the same ``X-Request-ID`` and headers as any other one.
    If the response had already started there is nothing safe left to send:
    the error is logged and re-raised so the server drops the connection.
    """

    def __init__(
        self,
        app: ASGIApp,
        gateway: PublicGateway,
        classifier: FailureClassifier | None = None,
    ) -> None:
        self.app = app
        self._gateway = gateway
        self._classifier = classifier or FailureClassifier()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            request = Request(scope)
            failure = self._classifier.classify(exc)
            logger.error(
                "unhandled %s on %s %s (request %s) -> %d %s",
                type(exc).__name__,
                request.method,
                request.url.path[:200],
                self._gateway.request_id(request),
                failure.status,
                failure.error,
                exc_info=exc,
            )
            if started:
                raise
            response = self._gateway.json_error(
                request, failure.error, failure.status, failure.retry_after_s
            )
            await response(scope, receive, send)
