"""Graceful failure on the public API, and who may name the visitor's address."""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
import pytest
from redis import exceptions as redis_errors
from scb_api.public.failures import FailureClassifier
from scb_api.security.challenges import ChallengeService
from scb_api.security.errors import ErrorCode
from scb_core.request_log import RequestLog
from scb_core.settings import DEFAULT_TRUSTED_PROXIES, AppSettings
from sqlalchemy import exc as sql_errors
from starlette.requests import Request

if TYPE_CHECKING:
    from tests.public.conftest import Harness


async def crash_with(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> httpx.Response:
    """POST a challenge whose handling raises ``error`` deep inside the route."""

    async def boom(*args: object, **kwargs: object) -> None:
        raise error

    ticket = await harness.ticket()
    monkeypatch.setattr(ChallengeService, "issue", boom)
    return await harness.challenge(ticket)


class TestUnexpectedErrors:
    @pytest.mark.parametrize(
        ("error", "status", "code", "retry_after"),
        [
            (httpx.ReadTimeout("slow upstream secret"), 504, "upstream_timeout", "10"),
            (TimeoutError("slow upstream secret"), 504, "upstream_timeout", "10"),
            (httpx.RemoteProtocolError("upstream secret"), 502, "upstream_error", "10"),
            (redis_errors.ConnectionError("redis secret"), 503, "unavailable", "5"),
            (redis_errors.TimeoutError("redis secret"), 503, "unavailable", "5"),
            (
                sql_errors.OperationalError("SELECT 1", {}, Exception("secret")),
                503,
                "unavailable",
                "5",
            ),
            (ConnectionResetError("socket secret"), 503, "unavailable", "5"),
            (RuntimeError("secret internals"), 503, "unavailable", None),
        ],
    )
    async def test_maps_to_a_clear_json_error(
        self,
        harness: Harness,
        monkeypatch: pytest.MonkeyPatch,
        error: BaseException,
        status: int,
        code: str,
        retry_after: str | None,
    ) -> None:
        response = await crash_with(harness, monkeypatch, error)
        assert response.status_code == status
        assert response.json() == {"error": code, "request_id": response.headers["x-request-id"]}
        assert response.headers.get("retry-after") == retry_after
        assert "secret" not in response.text
        assert response.headers["content-type"] == "application/json"

    async def test_crash_response_keeps_the_security_headers(
        self, harness: Harness, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = await crash_with(harness, monkeypatch, RuntimeError("boom"))
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
        assert "content-security-policy" in response.headers

    async def test_crash_is_logged_with_traceback_and_request_id(
        self, harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.ERROR, logger="scb_api.public.failures"):
            response = await crash_with(harness, monkeypatch, RuntimeError("boom"))
        records = [r for r in caplog.records if r.name == "scb_api.public.failures"]
        assert len(records) == 1
        assert records[0].exc_info is not None
        assert response.headers["x-request-id"] in records[0].getMessage()
        assert "/v1/session/challenge" in records[0].getMessage()

    async def test_refusal_is_answered_when_it_cannot_be_recorded(
        self, harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        async def down(*args: object, **kwargs: object) -> None:
            raise redis_errors.ConnectionError("down")

        monkeypatch.setattr(RequestLog, "security", down)
        with caplog.at_level(logging.ERROR):
            response = await harness.challenge("bad")
        assert (response.status_code, response.json()["error"]) == (401, "reverify")
        assert any(r.exc_info for r in caplog.records)


class TestClassifier:
    def test_unknown_errors_keep_the_widgets_code(self) -> None:
        failure = FailureClassifier().classify(ValueError("x"))
        assert (failure.error, failure.status, failure.retry_after_s) == ("unavailable", 503, None)

    def test_connect_timeout_is_a_timeout(self) -> None:
        assert FailureClassifier().classify(httpx.ConnectTimeout("x")).status == 504


class TestRetryAfter:
    @staticmethod
    def request() -> Request:
        return Request({"type": "http", "method": "GET", "path": "/", "headers": [], "state": {}})

    def test_429_always_carries_retry_after(self, harness: Harness) -> None:
        response = self.gateway(harness).error_response(self.request(), ErrorCode.SLOW_DOWN)
        assert response.status_code == 429
        assert int(response.headers["retry-after"]) > 0

    def test_429_retry_after_is_at_least_one_second(self, harness: Harness) -> None:
        response = self.gateway(harness).error_response(self.request(), ErrorCode.SLOW_DOWN, 0)
        assert response.headers["retry-after"] == "1"

    def test_open_ended_block_has_no_retry_after(self, harness: Harness) -> None:
        response = self.gateway(harness).error_response(self.request(), ErrorCode.BLOCKED)
        assert response.status_code == 403
        assert "retry-after" not in response.headers

    @staticmethod
    def gateway(harness: Harness) -> Any:
        for middleware in harness.app.user_middleware:
            gateway = middleware.kwargs.get("gateway")
            if gateway is not None:
                return gateway
        raise AssertionError("no gateway on the app")


class TestClientAddress:
    async def test_forwarded_for_is_used_when_cloudflare_header_is_absent(
        self, harness: Harness
    ) -> None:
        headers = harness.api_headers(**{"content-type": "application/json"})
        headers.pop("cf-connecting-ip")
        headers["x-forwarded-for"] = "1.2.3.4, 203.0.113.77"
        response = await harness.client.post(
            "/v1/session/challenge", content=b'{"ticket":"x"}', headers=headers
        )
        assert response.status_code == 401  # the ticket is bad, the address was fine
        assert str((await harness.security_rows())[-1].ip) == "203.0.113.77"

    async def test_untrusted_peer_cannot_name_another_address(self, harness: Harness) -> None:
        transport = httpx.ASGITransport(app=harness.app, client=("198.51.100.9", 40000))
        async with httpx.AsyncClient(transport=transport, base_url=harness.chat_origin) as client:
            headers = harness.api_headers(**{"content-type": "application/json"})
            headers["x-forwarded-for"] = "203.0.113.88"
            response = await client.post(
                "/v1/session/challenge", content=b'{"ticket":"x"}', headers=headers
            )
        assert response.status_code == 401
        assert str((await harness.security_rows())[-1].ip) == "198.51.100.9"


class TestTrustedProxySetting:
    BASE: ClassVar[dict[str, Any]] = {
        "database_url": "postgresql+asyncpg://u:p@h/db",
        "redis_url": "redis://h:6379/0",
        "app_master_key": base64.b64encode(b"m" * 32).decode(),
        "chat_domain": "chat.example.com",
    }

    def test_default_covers_docker_private_ranges(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("PUBLIC_TRUSTED_PROXIES", raising=False)
        assert AppSettings(**self.BASE).public_trusted_proxies == DEFAULT_TRUSTED_PROXIES

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("172.20.0.0/16", ("172.20.0.0/16",)),
            ("", ()),
            (" 10.9.0.0/16 , fd00::/8", ("10.9.0.0/16", "fd00::/8")),
        ],
    )
    def test_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: tuple[str, ...]
    ) -> None:
        monkeypatch.setenv("PUBLIC_TRUSTED_PROXIES", raw)
        got = tuple(str(n) for n in AppSettings(**self.BASE).public_trusted_proxies)
        assert got == expected
