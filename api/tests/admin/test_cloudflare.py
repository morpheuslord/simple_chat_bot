"""Cloudflare Access token checks."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from scb_api.admin import AdminAppFactory
from scb_api.admin.security.cloudflare import HttpJwksSource

from .conftest import Harness
from .fakes import FakeClock

TEAM = "acme"
ISSUER = f"https://{TEAM}.cloudflareaccess.com"
AUD = "aud-tag-123"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class StaticJwks:
    def __init__(self) -> None:
        self.keys: dict[str, Any] = {"kid1": KEY.public_key()}

    async def key_for(self, kid: str) -> Any | None:
        return self.keys.get(kid)


def make_token(
    key: Any = KEY,
    *,
    kid: str = "kid1",
    aud: str = AUD,
    iss: str = ISSUER,
    exp_in: int = 300,
    alg: str = "RS256",
) -> str:
    claims = {"aud": aud, "iss": iss, "exp": int(time.time()) + exp_in, "sub": "someone"}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


@pytest.fixture
async def cf() -> AsyncIterator[Harness]:
    h = Harness(cf_access_team_domain=TEAM, cf_access_aud=AUD)
    h.services.jwks = StaticJwks()
    # Rebuild the app so it uses the fake key source.
    h.app = AdminAppFactory(h.config, h.services).build()
    await h.open()
    yield h
    await h.close()


async def get(h: Harness, path: str, token: str | None) -> httpx.Response:
    headers = {"Cf-Access-Jwt-Assertion": token} if token is not None else {}
    return await h.client.get(path, headers=headers)  # type: ignore[union-attr]


class TestMiddleware:
    async def test_valid_token_reaches_the_app(self, cf: Harness) -> None:
        r = await get(cf, "/api/v1/auth/me", make_token())
        assert r.status_code == 401  # got through; the app wants a session

    async def test_missing_token(self, cf: Harness) -> None:
        r = await get(cf, "/api/v1/auth/me", None)
        assert r.status_code == 403 and r.json()["error"]["code"] == "access_denied"

    @pytest.mark.parametrize(
        "token",
        [
            "",
            "garbage",
            "a.b.c",
            "x" * 5000,
        ],
    )
    async def test_garbage_tokens(self, cf: Harness, token: str) -> None:
        assert (await get(cf, "/api/v1/auth/me", token)).status_code == 403

    async def test_wrong_audience(self, cf: Harness) -> None:
        assert (await get(cf, "/api/v1/auth/me", make_token(aud="other"))).status_code == 403

    async def test_wrong_issuer(self, cf: Harness) -> None:
        assert (
            await get(cf, "/api/v1/auth/me", make_token(iss="https://evil.cloudflareaccess.com"))
        ).status_code == 403

    async def test_expired(self, cf: Harness) -> None:
        assert (await get(cf, "/api/v1/auth/me", make_token(exp_in=-10))).status_code == 403

    async def test_signed_by_another_key(self, cf: Harness) -> None:
        assert (await get(cf, "/api/v1/auth/me", make_token(OTHER_KEY))).status_code == 403

    async def test_unknown_kid(self, cf: Harness) -> None:
        assert (await get(cf, "/api/v1/auth/me", make_token(kid="nope"))).status_code == 403

    async def test_alg_none_is_refused(self, cf: Harness) -> None:
        token = jwt.encode(
            {"aud": AUD, "iss": ISSUER, "exp": int(time.time()) + 99},
            None,  # type: ignore[arg-type]
            algorithm="none",
            headers={"kid": "kid1"},
        )
        assert (await get(cf, "/api/v1/auth/me", token)).status_code == 403

    async def test_hs256_signed_with_the_public_key_is_refused(self, cf: Harness) -> None:
        public_pem = KEY.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        claims = {"aud": AUD, "iss": ISSUER, "exp": int(time.time()) + 99}
        forged = _hs256(claims, public_pem)
        assert (await get(cf, "/api/v1/auth/me", forged)).status_code == 403

    async def test_token_without_expiry_is_refused(self, cf: Harness) -> None:
        token = jwt.encode(
            {"aud": AUD, "iss": ISSUER}, KEY, algorithm="RS256", headers={"kid": "kid1"}
        )
        assert (await get(cf, "/api/v1/auth/me", token)).status_code == 403

    async def test_healthz_skips_the_check(self, cf: Harness) -> None:
        assert (await get(cf, "/healthz", None)).status_code == 200

    async def test_login_is_covered_too(self, cf: Harness) -> None:
        r = await cf.client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})  # type: ignore[union-attr]
        assert r.status_code == 403

    async def test_not_enabled_means_no_check(self, harness: Harness) -> None:
        r = await harness.client.get("/api/v1/auth/me")  # type: ignore[union-attr]
        assert r.status_code == 401


def _hs256(claims: dict[str, Any], secret: bytes) -> str:
    """Build an HS256 token by hand, since PyJWT refuses PEM secrets for HMAC."""
    import base64
    import hashlib
    import hmac
    import json

    def b64(data: bytes) -> bytes:
        return base64.urlsafe_b64encode(data).rstrip(b"=")

    head = b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "kid1"}).encode())
    body = b64(json.dumps(claims).encode())
    sig = b64(hmac.new(secret, head + b"." + body, hashlib.sha256).digest())
    return (head + b"." + body + b"." + sig).decode()


class TestJwksSource:
    def make(
        self, handler: Callable[[httpx.Request], httpx.Response]
    ) -> tuple[HttpJwksSource, FakeClock, list[int]]:
        calls: list[int] = []

        def wrapped(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            return handler(request)

        clock = FakeClock()
        client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        return HttpJwksSource("acme.cloudflareaccess.com", clock, client), clock, calls

    @staticmethod
    def jwk(kid: str) -> dict[str, Any]:
        data = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
        return {**data, "kid": kid, "alg": "RS256", "use": "sig"}

    async def test_fetches_and_caches(self) -> None:
        src, clock, calls = self.make(
            lambda r: httpx.Response(200, json={"keys": [self.jwk("k1")]})
        )
        assert await src.key_for("k1") is not None
        assert await src.key_for("k1") is not None
        assert len(calls) == 1
        clock.advance(3601)
        await src.key_for("k1")
        assert len(calls) == 2

    async def test_unknown_kid_refetches_at_most_once_a_minute(self) -> None:
        src, clock, calls = self.make(
            lambda r: httpx.Response(200, json={"keys": [self.jwk("k1")]})
        )
        await src.key_for("k1")
        for _ in range(5):
            assert await src.key_for("ghost") is None
        assert len(calls) == 1
        clock.advance(61)
        assert await src.key_for("ghost") is None
        assert len(calls) == 2

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(500),
            httpx.Response(200, text="not json"),
            httpx.Response(200, json={"keys": [{"kid": "k1", "kty": "bogus"}]}),
            httpx.Response(200, json={"nothing": []}),
        ],
    )
    async def test_failures_yield_no_key_and_no_crash(self, response: httpx.Response) -> None:
        src, _, _ = self.make(lambda r: response)
        assert await src.key_for("k1") is None

    async def test_network_error(self) -> None:
        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        src, _, _ = self.make(boom)
        assert await src.key_for("k1") is None
