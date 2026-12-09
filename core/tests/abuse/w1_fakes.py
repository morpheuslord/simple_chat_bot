"""Temporary stand-ins for the W1 foundation modules.

W1 (clock, redis_store, crypto, bots) is built in parallel. Until it is merged,
these fakes follow the contract signatures so the gateway can be tested. They
are registered into ``sys.modules`` only when the real module is missing, and
this file is deleted once W1 lands.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib
import json
import sys
import types
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from redis.asyncio import Redis


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock(Clock):
    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class RedisStore:
    def __init__(self, url: str) -> None:
        self._client: Redis = Redis.from_url(url, decode_responses=True)

    @property
    def client(self) -> Redis:
        return self._client

    def key(self, *parts: str) -> str:
        return "scb:" + ":".join(parts)


class TokenAudience(StrEnum):
    EMBED = "embed"
    SESSION = "session"
    MEDIA = "media"


class TokenInvalid(Exception):
    pass


class TokenExpired(Exception):
    pass


class SignedTokenCodec:
    """HMAC codec in the contract's ``v1.<kid>.<payload>.<mac>`` shape."""

    def __init__(self, secret: bytes = b"k" * 32, clock: Clock | None = None) -> None:
        self._secret = secret
        self._clock = clock or Clock()

    def _mac(self, body: str) -> str:
        mac = hmac.new(self._secret, body.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).decode().rstrip("=")

    async def issue(self, audience: TokenAudience, claims: BaseModel, ttl: timedelta) -> str:
        exp = int((self._clock.now() + ttl).timestamp())
        payload = {"aud": str(audience), "exp": exp, "c": claims.model_dump(mode="json")}
        raw = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
        body = f"v1.k1.{raw}"
        return f"{body}.{self._mac(body)}"

    async def verify[T: BaseModel](self, token: str, audience: TokenAudience, model: type[T]) -> T:
        if len(token) > 2048:
            raise TokenInvalid("too long")
        parts = token.split(".")
        if len(parts) != 4 or parts[0] != "v1" or parts[1] != "k1":
            raise TokenInvalid("format")
        body = ".".join(parts[:3])
        if not hmac.compare_digest(self._mac(body).encode(), parts[3].encode()):
            raise TokenInvalid("signature")
        try:
            pad = "=" * (-len(parts[2]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(parts[2] + pad))
        except ValueError as exc:
            raise TokenInvalid("payload") from exc
        if payload.get("aud") != str(audience):
            raise TokenInvalid("audience")
        if payload["exp"] < self._clock.now().timestamp():
            raise TokenExpired("expired")
        try:
            return model.model_validate(payload["c"])
        except ValueError as exc:
            raise TokenInvalid("claims") from exc


class BotLook(BaseModel):
    title: str = "Assistant"
    logo_media_id: UUID | None = None
    bubble_position: str = "bottom-right"
    colors: dict[str, str] = Field(default_factory=dict)
    greeting: str = "Hi!"
    placeholder: str = "Ask a question"
    privacy_notice: str = "Messages are logged."
    theme: str = "auto"


class BotLimits(BaseModel):
    max_message_chars: int = 500
    messages_per_session: int = 10
    bot_messages_per_minute: int = 60
    daily_spend_cap_usd: Decimal = Decimal("2.00")
    history_turns: int = 4
    max_output_tokens: int = 400
    answer_timeout_s: int = 15


class BotMessages(BaseModel):
    greeting: str = "Hello there"
    refusal: str = "I can only help with our product."
    deflection: str = "Please contact sales."
    not_in_knowledge: str = "I don't have that information."
    unavailable: str = "Chat is unavailable right now."
    pleasantry_replies: dict[str, str] = Field(default_factory=dict)


class BotConfig(BaseModel):
    persona: str = ""
    purpose: str = ""
    instructions: str = ""
    restricted_topics: list[str] = Field(default_factory=list)
    restricted_patterns: list[str] = Field(default_factory=list)
    look: BotLook = Field(default_factory=BotLook)
    limits: BotLimits = Field(default_factory=BotLimits)
    messages: BotMessages = Field(default_factory=BotMessages)
    score_weights: dict[str, int] = Field(default_factory=dict)
    extra_injection_patterns: list[str] = Field(default_factory=list)


class BotView(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    public_id: str = "b_test"
    name: str = "Test bot"
    enabled: bool = True
    allowed_origins: list[str] = Field(default_factory=lambda: ["https://www.example.com"])
    config: BotConfig = Field(default_factory=BotConfig)


class BotRepository:
    def __init__(self, bots: list[BotView] | None = None) -> None:
        self.bots = {b.public_id: b for b in bots or []}

    async def get_public(self, public_id: str) -> BotView | None:
        return self.bots.get(public_id)

    async def get(self, bot_id: UUID) -> BotView | None:
        return next((b for b in self.bots.values() if b.id == bot_id), None)


class OriginPolicy:
    def __init__(self, allowed: list[str], allow_http_localhost: bool = False) -> None:
        self._allowed = allowed
        self._localhost = allow_http_localhost

    def allows(self, origin: str | None) -> bool:
        if not origin:
            return False
        parts = urlsplit(origin)
        if parts.path or parts.query or parts.fragment:
            return False
        for entry in self._allowed:
            if entry == origin:
                return True
            if entry.startswith("https://*.") and parts.scheme == "https":
                suffix = entry[len("https://*") :]
                if (parts.hostname or "").endswith(suffix) and parts.port is None:
                    return True
        return False

    def frame_ancestors(self) -> str:
        return " ".join(self._allowed) if self._allowed else "'none'"


_MODULES: dict[str, dict[str, Any]] = {
    "scb_core.clock": {"Clock": Clock, "FrozenClock": FrozenClock},
    "scb_core.redis_store": {"RedisStore": RedisStore},
    "scb_core.crypto": {
        "TokenAudience": TokenAudience,
        "TokenInvalid": TokenInvalid,
        "TokenExpired": TokenExpired,
        "SignedTokenCodec": SignedTokenCodec,
    },
    "scb_core.bots": {
        "BotLook": BotLook,
        "BotLimits": BotLimits,
        "BotMessages": BotMessages,
        "BotConfig": BotConfig,
        "BotView": BotView,
        "BotRepository": BotRepository,
        "OriginPolicy": OriginPolicy,
    },
}


def install() -> None:
    """Register each fake module whose real counterpart is not importable."""
    for name, members in _MODULES.items():
        try:
            importlib.import_module(name)
        except ImportError:
            module = types.ModuleType(name)
            module.__dict__.update(members)
            sys.modules[name] = module
