"""Shared Redis access with one key namespace for the whole platform."""

import re

from redis.asyncio import Redis
from redis.exceptions import RedisError


class RedisStore:
    """Owns one async Redis client and builds every key under the ``scb:`` prefix.

    Responses are decoded to ``str``; store JSON text rather than raw bytes.
    """

    PREFIX = "scb"
    MAX_PART_LENGTH = 256
    _SAFE_PART = re.compile(r"[^\s\x00-\x1f\x7f]+")

    def __init__(self, url: str) -> None:
        if not url.startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("Redis URL must start with redis://, rediss:// or unix://")
        self._client: Redis = Redis.from_url(url, decode_responses=True)

    @property
    def client(self) -> Redis:
        return self._client

    def key(self, *parts: str) -> str:
        """Build ``scb:part1:part2``. Parts must be non-empty and free of whitespace."""
        if not parts:
            raise ValueError("a Redis key needs at least one part")
        for part in parts:
            if len(part) > self.MAX_PART_LENGTH or not self._SAFE_PART.fullmatch(part):
                raise ValueError("Redis key parts must be short, non-empty and without whitespace")
        return ":".join((self.PREFIX, *parts))

    async def ping(self) -> bool:
        """Return True when the server answers, False when it cannot be reached."""
        try:
            return bool(await self._client.ping())
        except (RedisError, OSError):
            return False

    async def close(self) -> None:
        await self._client.aclose()
