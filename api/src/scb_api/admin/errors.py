"""Error types and the one JSON error envelope the dashboard relies on."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)


class AdminError(Exception):
    """Base for every error that maps to a clean API response."""

    status_code = 400
    code = "bad_request"

    def __init__(
        self,
        message: str = "Bad request.",
        *,
        headers: dict[str, str] | None = None,
        fields: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.headers = headers or {}
        self.fields = fields


class BadRequest(AdminError):
    pass


class Unauthenticated(AdminError):
    status_code = 401
    code = "unauthenticated"

    def __init__(self, message: str = "Sign in required.") -> None:
        super().__init__(message)


class InvalidCredentials(Unauthenticated):
    code = "invalid_credentials"

    def __init__(self) -> None:
        super().__init__("Wrong email or password.")


class InvalidCode(Unauthenticated):
    code = "invalid_code"

    def __init__(self) -> None:
        super().__init__("That code is not valid.")


class SessionExpired(Unauthenticated):
    code = "session_expired"

    def __init__(self) -> None:
        super().__init__("Your session has expired.")


class Forbidden(AdminError):
    status_code = 403
    code = "forbidden"


class MissingAccess(Forbidden):
    """The signed-in user's role does not reach this part of the dashboard."""

    def __init__(self, area: str, level: str) -> None:
        verb = "change" if level == "edit" else "see"
        super().__init__(f"Your account cannot {verb} {area}.")


class CsrfFailed(Forbidden):
    code = "csrf_failed"

    def __init__(self) -> None:
        super().__init__("CSRF check failed.")


class TotpRequired(Forbidden):
    """Two-factor is required for this account, so it cannot be skipped or turned off.

    Its own code keeps the dashboard from reading it as a change of access.
    """

    code = "totp_required"

    def __init__(self, message: str = "Two-factor sign-in is required for this account.") -> None:
        super().__init__(message)


class AccessDenied(Forbidden):
    code = "access_denied"

    def __init__(self) -> None:
        super().__init__("Access denied.")


class NotFound(AdminError):
    status_code = 404
    code = "not_found"

    def __init__(self, message: str = "Not found.") -> None:
        super().__init__(message)


class Conflict(AdminError):
    status_code = 409
    code = "conflict"


class PayloadTooLarge(AdminError):
    status_code = 413
    code = "payload_too_large"


class UnsupportedMedia(AdminError):
    status_code = 415
    code = "unsupported_media_type"


class ValidationFailed(AdminError):
    status_code = 422
    code = "validation_error"


class RateLimited(AdminError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            "Too many attempts. Try again later.",
            headers={"Retry-After": str(max(1, retry_after))},
        )


class TestCapReached(AdminError):
    __test__ = False  # not a pytest class
    status_code = 429
    code = "test_cap_reached"


class ProviderError(AdminError):
    status_code = 502
    code = "provider_error"


class Unavailable(AdminError):
    status_code = 503
    code = "unavailable"


# ---- AbuseIPDB lookups (the dashboard matches on these codes) ----


class InvalidIp(BadRequest):
    """The address to look up is not one single public IP."""

    code = "invalid_ip"

    def __init__(self) -> None:
        super().__init__("Only a single public IP address can be looked up.")


class IpIntelNotConfigured(Conflict):
    code = "ip_intel_not_configured"

    def __init__(
        self, message: str = "Add an AbuseIPDB API key in Settings to look up addresses."
    ) -> None:
        super().__init__(message)


class IpIntelRateLimited(AdminError):
    """AbuseIPDB's daily or per-second limit was hit; `Retry-After` carries its wait, if any."""

    status_code = 429
    code = "ip_intel_rate_limited"

    def __init__(self, retry_after: int | None = None) -> None:
        if retry_after is None:
            super().__init__("AbuseIPDB's lookup limit was reached. Try again later.")
            return
        wait = max(1, retry_after)
        super().__init__(
            f"AbuseIPDB's lookup limit was reached. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )


class IpIntelKeyRejected(ProviderError):
    code = "ip_intel_key_rejected"

    def __init__(self) -> None:
        super().__init__("AbuseIPDB did not accept the API key. Check it in Settings.")


class IpIntelUnavailable(ProviderError):
    code = "ip_intel_unavailable"

    def __init__(self, message: str = "AbuseIPDB could not be reached. Try again later.") -> None:
        super().__init__(message)


def new_request_id() -> str:
    return secrets.token_hex(8)


def error_response(
    request: Request | None,
    status: int,
    code: str,
    message: str,
    *,
    fields: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build the envelope. Never includes request input."""
    error: dict[str, Any] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    rid = getattr(request.state, "request_id", None) if request else None
    body = {"error": error, "request_id": rid or new_request_id()}
    return JSONResponse(body, status_code=status, headers=headers)


class ErrorHandlers:
    """Registers handlers so every failure uses the same envelope."""

    def install(self, app: FastAPI) -> None:
        app.add_exception_handler(AdminError, self._admin_error)  # type: ignore[arg-type]
        app.add_exception_handler(RequestValidationError, self._validation)  # type: ignore[arg-type]
        app.add_exception_handler(StarletteHTTPException, self._http)  # type: ignore[arg-type]
        app.add_exception_handler(Exception, self._unexpected)

    async def _admin_error(self, request: Request, exc: AdminError) -> JSONResponse:
        return error_response(
            request, exc.status_code, exc.code, exc.message, fields=exc.fields, headers=exc.headers
        )

    async def _validation(self, request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only the location and the rule text; never the submitted value.
        fields = [
            {"path": ".".join(str(p) for p in e["loc"]), "message": str(e["msg"])}
            for e in exc.errors()
        ]
        return error_response(
            request, 422, "validation_error", "The request is not valid.", fields=fields
        )

    async def _http(self, request: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "not_found", 405: "bad_request", 413: "payload_too_large"}
        return error_response(
            request,
            exc.status_code,
            codes.get(exc.status_code, "bad_request"),
            "Not found." if exc.status_code == 404 else "Request not allowed.",
        )

    async def _unexpected(self, request: Request, exc: Exception) -> JSONResponse:
        """Log the whole traceback under the request id; the caller only gets that id.

        The id is fixed on the request first, so the log line and the response
        always name the same one.
        """
        rid = getattr(request.state, "request_id", None) or new_request_id()
        request.state.request_id = rid
        log.error(
            "unhandled admin error %s on %s %s (request %s)",
            type(exc).__name__,
            request.method,
            request.url.path[:200],
            rid,
            exc_info=exc,
        )
        return error_response(request, 500, "internal_error", "Something went wrong.")
