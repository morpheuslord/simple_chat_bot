from __future__ import annotations

import json
from collections.abc import Callable
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from scb_api.security.turnstile import TurnstileUnavailable, TurnstileVerifier

GOOD = {
    "success": True,
    "hostname": "chat.example.com",
    "action": "chat",
    "cdata": "nonce-123",
    "error-codes": [],
}


def verifier(handler: Callable[[httpx.Request], httpx.Response]) -> TurnstileVerifier:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return TurnstileVerifier(client, SecretStr("s3cret"), "chat.example.com", timeout_s=1)


def answer(body: object, status: int = 200) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=json.dumps(body).encode())

    return handler


async def test_good_token_passes_and_sends_expected_form() -> None:
    seen: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(parse_qs(request.content.decode()))
        return httpx.Response(200, json=GOOD)

    verdict = await verifier(handler).verify("tok", "203.0.113.9", "chat", "nonce-123")
    assert verdict.passed and verdict.reasons == ()
    form = seen[0]
    assert form["secret"] == ["s3cret"]
    assert form["response"] == ["tok"]
    assert form["remoteip"] == ["203.0.113.9"]
    assert len(form["idempotency_key"][0]) == 36


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"success": False}, "not-successful"),
        ({"hostname": "evil.example.com"}, "hostname"),
        ({"hostname": None}, "hostname"),
        ({"action": "login"}, "action"),
        ({"action": None}, "action"),
        ({"cdata": "other-nonce"}, "cdata"),
        ({"cdata": None}, "cdata"),
        ({"cdata": "nonce-123 "}, "cdata"),
    ],
)
async def test_mismatches_fail(change: dict[str, object], reason: str) -> None:
    verdict = await verifier(answer(GOOD | change)).verify("tok", "1.2.3.4", "chat", "nonce-123")
    assert not verdict.passed
    assert reason in verdict.reasons


async def test_hostname_comparison_ignores_case() -> None:
    body = GOOD | {"hostname": "CHAT.Example.com"}
    assert (await verifier(answer(body)).verify("tok", "1.2.3.4", "chat", "nonce-123")).passed


@pytest.mark.parametrize("token", ["", "x" * 2049])
async def test_bad_token_shape_fails_without_calling_out(token: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("should not call siteverify")

    verdict = await verifier(handler).verify(token, "1.2.3.4", "chat", "n")
    assert not verdict.passed


@pytest.mark.parametrize(
    "handler",
    [
        answer(GOOD, status=500),
        answer(GOOD, status=503),
        answer(GOOD, status=404),
        answer("not an object"),
        answer({"no": "success"}),
        answer({"success": False, "error-codes": ["internal-error"]}),
        answer({"success": False, "error-codes": ["invalid-input-secret"]}),
    ],
)
async def test_outages_raise_unavailable(
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    with pytest.raises(TurnstileUnavailable):
        await verifier(handler).verify("tok", "1.2.3.4", "chat", "nonce-123")


async def test_timeouts_raise_unavailable_after_one_retry() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(TurnstileUnavailable):
        await verifier(handler).verify("tok", "1.2.3.4", "chat", "nonce-123")
    assert calls == 2


async def test_retry_reuses_idempotency_key_and_can_succeed() -> None:
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(parse_qs(request.content.decode())["idempotency_key"][0])
        if len(keys) == 1:
            return httpx.Response(502)
        return httpx.Response(200, json=GOOD)

    verdict = await verifier(handler).verify("tok", "1.2.3.4", "chat", "nonce-123")
    assert verdict.passed
    assert keys[0] == keys[1]


async def test_invalid_visitor_token_is_a_failure_not_an_outage() -> None:
    body = {"success": False, "error-codes": ["invalid-input-response"]}
    verdict = await verifier(answer(body)).verify("tok", "1.2.3.4", "chat", "nonce-123")
    assert not verdict.passed
