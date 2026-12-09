"""Server-side verification of Cloudflare Turnstile tokens."""

from __future__ import annotations

import secrets
import uuid

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError


class TurnstileUnavailable(Exception):
    """Turnstile could not give an answer (timeout, 5xx, our own bad config).

    Never the visitor's fault, so it is never scored.
    """


class TurnstileVerdict(BaseModel):
    """Whether a token passed, and the internal reasons if it did not."""

    model_config = ConfigDict(frozen=True)

    passed: bool
    reasons: tuple[str, ...] = ()


class _SiteverifyResponse(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    success: bool
    hostname: str | None = None
    action: str | None = None
    cdata: str | None = None
    error_codes: list[str] = Field(default_factory=list, alias="error-codes")


class TurnstileVerifier:
    """Calls Turnstile siteverify and checks the answer belongs to our challenge."""

    SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    MAX_TOKEN_LENGTH = 2048
    ATTEMPTS = 2
    # Error codes that mean our side is broken, not the visitor.
    _OUR_FAULT = frozenset(
        {"missing-input-secret", "invalid-input-secret", "internal-error", "bad-request"}
    )

    def __init__(
        self,
        http: httpx.AsyncClient,
        secret: SecretStr | None,
        expected_hostname: str,
        timeout_s: float = 5.0,
    ) -> None:
        self._http = http
        self._secret = secret
        self._hostname = expected_hostname.lower()
        self._timeout = timeout_s

    async def verify(
        self, token: str, remote_ip: str, expected_action: str, expected_cdata: str
    ) -> TurnstileVerdict:
        """Check a token. Raises TurnstileUnavailable when Turnstile can't answer."""
        secret = self._secret
        if secret is None:
            raise TurnstileUnavailable("no Turnstile secret is configured")
        if not token or len(token) > self.MAX_TOKEN_LENGTH:
            return TurnstileVerdict(passed=False, reasons=("token-shape",))
        answer = await self._siteverify(secret, token, remote_ip)
        if set(answer.error_codes) & self._OUR_FAULT:
            raise TurnstileUnavailable("turnstile reported a server-side problem")
        reasons: list[str] = []
        if not answer.success:
            reasons.append("not-successful")
        if (answer.hostname or "").lower() != self._hostname:
            reasons.append("hostname")
        if answer.action != expected_action:
            reasons.append("action")
        if answer.cdata is None or not secrets.compare_digest(answer.cdata, expected_cdata):
            reasons.append("cdata")
        return TurnstileVerdict(passed=not reasons, reasons=tuple(reasons))

    async def _siteverify(
        self, secret: SecretStr, token: str, remote_ip: str
    ) -> _SiteverifyResponse:
        # The idempotency key lets the one retry re-check the same token safely.
        form = {
            "secret": secret.get_secret_value(),
            "response": token,
            "remoteip": remote_ip,
            "idempotency_key": str(uuid.UUID(bytes=secrets.token_bytes(16), version=4)),
        }
        response: httpx.Response | None = None
        for _ in range(self.ATTEMPTS):
            try:
                response = await self._http.post(
                    self.SITEVERIFY_URL, data=form, timeout=self._timeout
                )
            except httpx.HTTPError:
                response = None
                continue
            if response.status_code < 500:
                break
        if response is None or response.status_code != 200:
            raise TurnstileUnavailable("siteverify did not answer")
        try:
            return _SiteverifyResponse.model_validate_json(response.content)
        except ValidationError as exc:
            raise TurnstileUnavailable("siteverify returned an unreadable body") from exc
