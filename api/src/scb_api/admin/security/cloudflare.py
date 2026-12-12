"""Cloudflare Access tokens: the team's signing keys and the token check.

`security.remote.RemoteAccessMiddleware` decides which requests need a token.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Protocol

import httpx
import jwt

from ..ports import Clock

log = logging.getLogger(__name__)
HEADER = "cf-access-jwt-assertion"


class JwksSource(Protocol):
    async def key_for(self, kid: str) -> Any | None: ...


class HttpJwksSource:
    """Fetches the team's public keys and caches them for an hour."""

    def __init__(self, team_domain: str, clock: Clock, client: httpx.AsyncClient | None = None):
        self._url = f"https://{team_domain}/cdn-cgi/access/certs"
        self._clock = clock
        self._client = client or httpx.AsyncClient(timeout=5)
        self._keys: dict[str, Any] = {}
        self._fetched: datetime | None = None

    async def key_for(self, kid: str) -> Any | None:
        now = self._clock.now()
        stale = self._fetched is None or now - self._fetched > timedelta(hours=1)
        # An unknown kid may mean rotated keys; refetch, but at most once a minute.
        unknown_ok = kid not in self._keys and (
            self._fetched is None or now - self._fetched > timedelta(minutes=1)
        )
        if stale or unknown_ok:
            await self._refresh(now)
        return self._keys.get(kid)

    async def _refresh(self, now: datetime) -> None:
        try:
            resp = await self._client.get(self._url)
            resp.raise_for_status()
            self._keys = {
                k["kid"]: jwt.PyJWK(k).key for k in resp.json().get("keys", []) if "kid" in k
            }
            self._fetched = now
        except (httpx.HTTPError, ValueError, jwt.PyJWTError):
            log.warning("could not refresh Cloudflare Access keys")


class CloudflareAccessVerifier:
    """Validates the `Cf-Access-Jwt-Assertion` token."""

    def __init__(self, team_domain: str, audience: str, keys: JwksSource) -> None:
        self._issuer = f"https://{team_domain}"
        self._audience = audience
        self._keys = keys

    async def verify(self, token: str) -> bool:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            if not isinstance(kid, str):
                return False
            key = await self._keys.key_for(kid)
            if key is None:
                return False
            jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                options={"require": ["exp", "iss", "aud"]},
            )
            return True
        except jwt.PyJWTError:
            return False


# TEMP LOCAL SHIM (api-sessions agent, not committed)
from starlette.middleware.base import BaseHTTPMiddleware as _B  # noqa: E402


class CloudflareAccessMiddleware(_B):
    def __init__(self, app: Any, verifier: CloudflareAccessVerifier) -> None:
        super().__init__(app)
