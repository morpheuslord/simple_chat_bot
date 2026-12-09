"""Short-lived signed tokens (embed tickets, session keys, media signatures)."""

import base64
import binascii
import hashlib
import hmac
import json
import re
from datetime import timedelta
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr, ValidationError

from scb_core.clock import Clock
from scb_core.crypto.errors import TokenExpired, TokenInvalid
from scb_core.crypto.signing_keys import SigningKeyRing


class TokenAudience(StrEnum):
    """What a token is for. A token only verifies for the audience it was issued to."""

    EMBED = "embed"
    SESSION = "session"
    MEDIA = "media"


class TokenEnvelope(BaseModel):
    """The signed payload around the caller's claims."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    aud: StrictStr
    iat: StrictInt
    exp: StrictInt
    claims: dict[str, Any]


class Base64Url:
    """Unpadded URL-safe base64 that refuses anything non-canonical."""

    _ALPHABET: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z0-9_-]+")

    @staticmethod
    def encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @classmethod
    def decode(cls, text: str) -> bytes:
        if not cls._ALPHABET.fullmatch(text) or len(text) % 4 == 1:
            raise TokenInvalid("bad base64")
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        except (binascii.Error, ValueError):
            raise TokenInvalid("bad base64") from None
        if cls.encode(raw) != text:
            raise TokenInvalid("non-canonical base64")
        return raw


class SignedTokenCodec:
    """Issues and verifies ``v1.<kid>.<payload>.<signature>`` tokens.

    The payload is JSON holding the audience, issue and expiry times, and the
    caller's claims; the signature is HMAC-SHA256 over everything before it.
    Verification checks the signature before looking at anything inside.
    """

    VERSION: ClassVar[str] = "v1"
    MAX_LENGTH: ClassVar[int] = 2048
    SIGNATURE_BYTES: ClassVar[int] = 32
    # How far in the future an issue time may be, to allow for clock drift.
    CLOCK_SKEW_SECONDS: ClassVar[int] = 60

    def __init__(self, key_ring: SigningKeyRing, clock: Clock) -> None:
        self._keys = key_ring
        self._clock = clock

    async def issue(self, audience: TokenAudience, claims: BaseModel, ttl: timedelta) -> str:
        audience = TokenAudience(audience)
        seconds = int(ttl.total_seconds())
        if seconds < 1 or ttl > self._keys.max_token_lifetime:
            raise ValueError("token lifetime must be at least 1 second and within the maximum")
        key = await self._keys.current()
        issued_at = int(self._clock.now().timestamp())
        envelope = TokenEnvelope(
            aud=audience.value,
            iat=issued_at,
            exp=issued_at + seconds,
            claims=claims.model_dump(mode="json"),
        )
        payload = json.dumps(envelope.model_dump(), separators=(",", ":"), sort_keys=True)
        signed = f"{self.VERSION}.{key.kid}.{Base64Url.encode(payload.encode())}"
        token = f"{signed}.{Base64Url.encode(self._sign(key.secret, signed))}"
        if len(token) > self.MAX_LENGTH:
            raise ValueError("claims are too large for a token")
        return token

    async def verify[T: BaseModel](self, token: str, audience: TokenAudience, model: type[T]) -> T:
        """Return the claims as ``model``, or raise TokenInvalid / TokenExpired."""
        if not isinstance(token, str) or len(token) > self.MAX_LENGTH or not token.isascii():
            raise TokenInvalid("malformed token")
        parts = token.split(".")
        if len(parts) != 4 or parts[0] != self.VERSION:
            raise TokenInvalid("malformed token")
        _, kid, payload_text, signature_text = parts
        signature = Base64Url.decode(signature_text)
        payload = Base64Url.decode(payload_text)
        key = await self._keys.get(kid)
        if key is None or len(signature) != self.SIGNATURE_BYTES:
            raise TokenInvalid("unknown key or bad signature")
        signed = token[: -(len(signature_text) + 1)]
        if not hmac.compare_digest(self._sign(key.secret, signed), signature):
            raise TokenInvalid("bad signature")
        envelope = self._envelope(payload)
        if not hmac.compare_digest(envelope.aud.encode(), TokenAudience(audience).value.encode()):
            raise TokenInvalid("wrong audience")
        now = self._clock.now().timestamp()
        lifetime = envelope.exp - envelope.iat
        if envelope.iat > now + self.CLOCK_SKEW_SECONDS or lifetime < 1:
            raise TokenInvalid("bad token times")
        if lifetime > self._keys.max_token_lifetime.total_seconds():
            raise TokenInvalid("bad token times")
        if now >= envelope.exp:
            raise TokenExpired("token expired")
        try:
            return model.model_validate(envelope.claims)
        except ValidationError:
            raise TokenInvalid("claims do not match") from None

    @staticmethod
    def _sign(secret: bytes, signed: str) -> bytes:
        return hmac.new(secret, signed.encode("ascii"), hashlib.sha256).digest()

    @staticmethod
    def _envelope(payload: bytes) -> TokenEnvelope:
        try:
            return TokenEnvelope.model_validate(json.loads(payload))
        except (ValueError, ValidationError):
            raise TokenInvalid("bad payload") from None
