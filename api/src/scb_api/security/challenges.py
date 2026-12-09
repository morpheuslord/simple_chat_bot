"""Single-use verification challenges kept in Redis."""

from __future__ import annotations

import re
import secrets

from pydantic import BaseModel, ConfigDict, ValidationError
from scb_core.clock import Clock
from scb_core.redis_store import RedisStore


class Challenge(BaseModel):
    """One pending verification, bound to a bot, IP, user agent and parent page."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    challenge_id: str
    nonce: str
    bot_id: str
    ip_hash: str
    ua_hash: str
    parent_origin: str
    expires_at: float

    def is_expired(self, now: float) -> bool:
        return now >= self.expires_at


class ChallengeService:
    """Issues challenges and consumes each one at most once.

    Expiry is decided by the injected clock. The Redis key lives twice as
    long so a slow but honest visitor gets "expired" rather than "unknown",
    which keeps unknown/replayed challenges distinguishable for scoring.
    """

    ACTION = "chat"
    _ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

    def __init__(self, store: RedisStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def issue(
        self, bot_id: str, ip_hash: str, ua_hash: str, parent_origin: str, ttl_s: int
    ) -> Challenge:
        challenge = Challenge(
            challenge_id=secrets.token_urlsafe(24),
            nonce=secrets.token_urlsafe(24),
            bot_id=bot_id,
            ip_hash=ip_hash,
            ua_hash=ua_hash,
            parent_origin=parent_origin,
            expires_at=self._clock.now().timestamp() + ttl_s,
        )
        await self._store.client.set(
            self._key(challenge.challenge_id),
            challenge.model_dump_json(),
            ex=ttl_s * 2,
            nx=True,
        )
        return challenge

    async def consume(self, challenge_id: str) -> Challenge | None:
        """Take a challenge out of Redis. Returns None if unknown or already used."""
        if not self._ID_PATTERN.match(challenge_id):
            return None
        raw = await self._store.client.getdel(self._key(challenge_id))
        if raw is None:
            return None
        try:
            return Challenge.model_validate_json(raw)
        except ValidationError:
            return None

    def _key(self, challenge_id: str) -> str:
        return self._store.key("challenge", challenge_id)
