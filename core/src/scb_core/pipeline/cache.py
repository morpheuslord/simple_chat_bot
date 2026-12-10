"""The answer cache: repeated first questions answered without a model call.

It sits after every gate (gateway checks, input guard, spend cap) and right
before the answer call, so a hit only skips the model. Only `answered`
replies that passed the grounding check on their own (the judge was never
needed), given to the first message of a session, are stored, and only
first messages look them up: a follow-up depends on what came before it.

Redis keys, all under ``scb:cache:{bot_id}``:

- ``gen``: the bot's generation. Bumping it (one INCR) hides every entry at
  once; the old ones are never read again and expire on their own.
- ``stats``: hits, misses and when the cache was last cleared.
- ``{gen}:{fp}:e:{digest}``: one entry (JSON), expires with the TTL.
- ``{gen}:{fp}:idx``: entry digests scored by creation time, oldest dropped first.
- ``{gen}:{fp}:vec``: entry digest to question vector, for near-duplicates.
- ``{gen}:{fp}:hits``: entry digest to times served.
- ``{gen}:{fp}:ver``: bumped on every write so processes reload the vectors.

``fp`` fingerprints the bot's name and configuration (everything except the
cache section), so a config change starts a fresh cache by itself.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import math
import struct
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from scb_core.bots import BotView
from scb_core.clock import Clock
from scb_core.pipeline.models import CacheHit, CacheMatch, ReplyLabel
from scb_core.pipeline.router import RoutedReply
from scb_core.redis_store import RedisStore

logger = logging.getLogger(__name__)


class QuestionNormaliser:
    """Folds away differences that don't change a question: Unicode width and
    compatibility forms (NFKC), case, runs of spaces, and punctuation or
    invisible characters at either end. "  What's the PRICE?? " and
    "what's the price" give the same text, and so the same digest."""

    MAX_CHARS: ClassVar[int] = 4000

    def normalise(self, text: str) -> str:
        folded = unicodedata.normalize("NFKC", text[: self.MAX_CHARS * 2]).casefold()
        return self._trim(" ".join(folded.split()))[: self.MAX_CHARS]

    @staticmethod
    def digest(normalised: str) -> str:
        return hashlib.sha256(normalised.encode("utf-8")).hexdigest()

    @staticmethod
    def _trim(text: str) -> str:
        def edge(ch: str) -> bool:
            # Punctuation, separators and control/format characters (zero-width spaces).
            return unicodedata.category(ch)[0] in "PZC"

        start, end = 0, len(text)
        while start < end and edge(text[start]):
            start += 1
        while end > start and edge(text[end - 1]):
            end -= 1
        return text[start:end]


class CacheGenerations:
    """The per-bot generation counter behind every cache key.

    Bumped when the bot's approved knowledge changes (the topic summary store
    calls `knowledge_changed`), when the bot is saved, and on "Clear cache".
    """

    def __init__(self, store: RedisStore) -> None:
        self._store = store

    def key(self, bot_id: UUID) -> str:
        return self._store.key("cache", str(bot_id), "gen")

    async def current(self, bot_id: UUID) -> int:
        return int(await self._store.client.get(self.key(bot_id)) or 0)

    async def bump(self, bot_id: UUID) -> int:
        return int(await self._store.client.incr(self.key(bot_id)))

    async def knowledge_changed(self, bot_id: UUID) -> None:
        await self.bump(bot_id)


# ---------------------------------------------------------------- stored shapes


class CachedEntry(BaseModel):
    """One cached answer, stored as JSON. The reply is kept exactly as sent."""

    version: Literal[1] = 1
    question: str = Field(max_length=300)
    reply: RoutedReply
    created_at: datetime


class CacheEntryView(BaseModel):
    question: str
    hits: int
    created_at: datetime


class CacheStats(BaseModel):
    """What the dashboard shows about one bot's cache."""

    enabled: bool
    entries: int
    hits: int
    misses: int
    hit_rate: float | None
    last_cleared_at: datetime | None
    ttl_hours: int
    max_entries: int
    top: list[CacheEntryView] = Field(default_factory=list)


@dataclass(frozen=True)
class CachedAnswer:
    reply: RoutedReply
    hit: CacheHit


@dataclass(frozen=True)
class CacheSpace:
    """The keys of one bot's cache for one generation and configuration."""

    store: RedisStore
    bot_id: UUID
    generation: int
    fingerprint: str

    def _key(self, *parts: str) -> str:
        return self.store.key(
            "cache", str(self.bot_id), str(self.generation), self.fingerprint, *parts
        )

    def entry(self, digest: str) -> str:
        return self._key("e", digest)

    @property
    def index(self) -> str:
        return self._key("idx")

    @property
    def vectors(self) -> str:
        return self._key("vec")

    @property
    def hits(self) -> str:
        return self._key("hits")

    @property
    def version(self) -> str:
        return self._key("ver")

    @property
    def stats(self) -> str:
        return self.stats_key(self.store, self.bot_id)

    @staticmethod
    def stats_key(store: RedisStore, bot_id: UUID) -> str:
        """Counters outlive generations, so they sit beside them, not inside."""
        return store.key("cache", str(bot_id), "stats")


@dataclass(frozen=True)
class CachePolicy:
    """The bot's cache settings, with the TTL capped by request-log retention."""

    threshold: float
    ttl: timedelta
    max_entries: int

    @property
    def ttl_s(self) -> int:
        return int(self.ttl.total_seconds())


class VectorCodec:
    """Question vectors as ``model|base64(float32 little-endian)`` text, since the
    Redis client hands back strings."""

    @staticmethod
    def encode(model: str, vector: list[float]) -> str:
        packed = struct.pack(f"<{len(vector)}f", *vector)
        return f"{model}|{base64.b64encode(packed).decode('ascii')}"

    @staticmethod
    def decode(value: str | bytes) -> tuple[str, tuple[float, ...]] | None:
        model, _, encoded = AnswerCache.text(value).rpartition("|")
        try:
            packed = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return None
        if not packed or len(packed) % 4:
            return None
        vector = struct.unpack(f"<{len(packed) // 4}f", packed)
        return (model, vector) if all(math.isfinite(v) for v in vector) else None


@dataclass(frozen=True)
class _VectorSnapshot:
    """One process's copy of a cache's vectors, reused until its version moves."""

    version: str | bytes | None
    items: list[tuple[str, str, tuple[float, ...], float]]  # digest, model, vector, norm


class AnswerCache:
    """Per-bot cache of grounded first answers, keyed by normalised question.

    Every Redis problem is logged and treated as a miss: the cache can make
    an answer faster, never make it fail.
    """

    MAX_ENTRY_BYTES: ClassVar[int] = 32_768
    QUESTION_CHARS: ClassVar[int] = 300
    TOP_ENTRIES: ClassVar[int] = 20
    STATS_TTL: ClassVar[timedelta] = timedelta(days=400)

    def __init__(
        self,
        store: RedisStore,
        clock: Clock,
        retention_days: int,
        generations: CacheGenerations | None = None,
        normaliser: QuestionNormaliser | None = None,
        memo_size: int = 32,
    ) -> None:
        if retention_days < 1:
            raise ValueError("retention must be at least one day")
        self._store = store
        self._clock = clock
        self._retention = timedelta(days=retention_days)
        self.generations = generations or CacheGenerations(store)
        self._normaliser = normaliser or QuestionNormaliser()
        self._memo: OrderedDict[str, _VectorSnapshot] = OrderedDict()
        self._memo_size = memo_size

    # ------------------------------------------------------------ public

    async def open(self, bot: BotView, question: str) -> CacheLookup | None:
        """A lookup for one first message, or None when the bot has the cache
        off, nothing is left of the question after normalising, or Redis
        can't be reached."""
        if not bot.config.cache.enabled:
            return None
        normalised = self._normaliser.normalise(question)
        if not normalised:
            return None
        try:
            space = await self._space(bot)
        except Exception as exc:
            logger.warning("answer cache unavailable: %s", type(exc).__name__)
            return None
        return CacheLookup(
            self, space, self.policy(bot), self._normaliser.digest(normalised), question
        )

    def policy(self, bot: BotView) -> CachePolicy:
        settings = bot.config.cache
        return CachePolicy(
            threshold=settings.similarity_threshold,
            ttl=min(timedelta(hours=settings.ttl_hours), self._retention),
            max_entries=settings.max_entries,
        )

    async def stats(self, bot: BotView) -> CacheStats:
        """Counts and the most-served entries of the bot's current cache."""
        space = await self._space(bot)
        policy = self.policy(bot)
        client = self._store.client
        async with client.pipeline(transaction=False) as pipe:
            pipe.hgetall(space.stats)
            pipe.zrangebyscore(space.index, self._cutoff(policy), "+inf", withscores=True)
            pipe.hgetall(space.hits)
            counters, members, served = await pipe.execute()
        hits, misses = self._count(counters, "hits"), self._count(counters, "misses")
        ranked = sorted(members, key=lambda m: (self._count(served, m[0]), m[1]), reverse=True)[
            : self.TOP_ENTRIES
        ]
        raw = await client.mget([space.entry(d) for d, _ in ranked]) if ranked else []
        top = [
            CacheEntryView(
                question=entry.question,
                hits=self._count(served, digest),
                created_at=entry.created_at,
            )
            for (digest, _), value in zip(ranked, raw, strict=True)
            if (entry := self._parse(value, policy)) is not None
        ]
        cleared = counters.get("cleared_at")
        return CacheStats(
            enabled=bot.config.cache.enabled,
            entries=len(members),
            hits=hits,
            misses=misses,
            hit_rate=round(hits / (hits + misses), 4) if hits + misses else None,
            last_cleared_at=datetime.fromisoformat(cleared) if cleared else None,
            ttl_hours=policy.ttl_s // 3600,
            max_entries=policy.max_entries,
            top=top,
        )

    async def clear(self, bot: BotView) -> CacheStats:
        """Hide every entry (new generation) and restart the counters."""
        key = self.generations.key(bot.id)
        stats = CacheSpace.stats_key(self._store, bot.id)
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.hset(
                stats,
                mapping={"hits": 0, "misses": 0, "cleared_at": self._clock.now().isoformat()},
            )
            pipe.expire(stats, int(self.STATS_TTL.total_seconds()))
            await pipe.execute()
        return await self.stats(bot)

    # ------------------------------------------------------------ used by CacheLookup

    def now(self) -> datetime:
        return self._clock.now()

    async def fetch(
        self, space: CacheSpace, digest: str, policy: CachePolicy
    ) -> CachedEntry | None:
        key = space.entry(digest)
        raw = await self._store.client.get(key)
        entry = self._parse(raw, policy)
        if raw is not None and entry is None:
            await self._forget(space, [digest])
        return entry

    async def nearest(
        self, space: CacheSpace, vector: list[float], model: str
    ) -> tuple[str, float] | None:
        """The stored question most similar to `vector` (cosine), by brute force."""
        query_norm = math.sqrt(math.fsum(v * v for v in vector))
        if not query_norm or not all(math.isfinite(v) for v in vector):
            return None
        best: tuple[str, float] | None = None
        for digest, stored_model, stored, norm in (await self._vectors(space)).items:
            if stored_model != model or len(stored) != len(vector) or not norm:
                continue
            score = math.sumprod(vector, stored) / (query_norm * norm)
            if best is None or score > best[1]:
                best = (digest, score)
        return best

    async def record_hit(self, space: CacheSpace, digest: str) -> None:
        async with self._store.client.pipeline(transaction=False) as pipe:
            pipe.hincrby(space.stats, "hits", 1)
            pipe.expire(space.stats, int(self.STATS_TTL.total_seconds()))
            pipe.hincrby(space.hits, digest, 1)
            await pipe.execute()

    async def record_miss(self, space: CacheSpace) -> None:
        async with self._store.client.pipeline(transaction=False) as pipe:
            pipe.hincrby(space.stats, "misses", 1)
            pipe.expire(space.stats, int(self.STATS_TTL.total_seconds()))
            await pipe.execute()

    async def save(
        self,
        space: CacheSpace,
        policy: CachePolicy,
        digest: str,
        entry: CachedEntry,
        vector: str | None,
    ) -> bool:
        payload = entry.model_dump_json()
        if len(payload.encode("utf-8")) + len(vector or "") > self.MAX_ENTRY_BYTES:
            return False
        ttl = policy.ttl_s
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.set(space.entry(digest), payload, ex=ttl)
            pipe.zadd(space.index, {digest: entry.created_at.timestamp()})
            pipe.hdel(space.hits, digest)
            if vector is not None:
                pipe.hset(space.vectors, digest, vector)
            pipe.incr(space.version)
            for key in (space.index, space.vectors, space.hits, space.version):
                pipe.expire(key, ttl)
            await pipe.execute()
        await self._trim(space, policy)
        return True

    # ------------------------------------------------------------ internals

    async def _space(self, bot: BotView) -> CacheSpace:
        generation = await self.generations.current(bot.id)
        return CacheSpace(self._store, bot.id, generation, self._fingerprint(bot))

    @staticmethod
    def _fingerprint(bot: BotView) -> str:
        config = bot.config.model_dump_json(exclude={"cache"})
        return hashlib.sha256(f"{bot.name}\n{config}".encode()).hexdigest()[:16]

    def _cutoff(self, policy: CachePolicy) -> float:
        return (self._clock.now() - policy.ttl).timestamp()

    def _parse(self, raw: str | bytes | None, policy: CachePolicy) -> CachedEntry | None:
        """A usable entry, or None when missing, malformed or older than the TTL."""
        if raw is None:
            return None
        try:
            entry = CachedEntry.model_validate_json(raw)
        except ValidationError:
            logger.warning("ignored a malformed answer cache entry")
            return None
        if entry.reply.label is not ReplyLabel.ANSWERED or not entry.reply.text.strip():
            logger.warning("ignored an answer cache entry that is not an answer")
            return None
        if entry.created_at.timestamp() <= self._cutoff(policy):
            return None
        return entry

    async def _vectors(self, space: CacheSpace) -> _VectorSnapshot:
        """The cache's vectors, read from Redis only when another write moved
        its version since this process last looked."""
        client = self._store.client
        version = await client.get(space.version)
        memo = self._memo.get(space.index)
        if memo is not None and memo.version == version:
            self._memo.move_to_end(space.index)
            return memo
        raw = await client.hgetall(space.vectors)
        items: list[tuple[str, str, tuple[float, ...], float]] = []
        for digest, value in raw.items():
            decoded = VectorCodec.decode(value)
            if decoded is not None:
                model, vector = decoded
                norm = math.sqrt(math.fsum(v * v for v in vector))
                items.append((self.text(digest), model, vector, norm))
        snapshot = _VectorSnapshot(version, items)
        self._memo[space.index] = snapshot
        self._memo.move_to_end(space.index)
        while len(self._memo) > self._memo_size:
            self._memo.popitem(last=False)
        return snapshot

    async def _trim(self, space: CacheSpace, policy: CachePolicy) -> None:
        """Drop entries past the TTL, then the oldest beyond `max_entries`.
        The index is sorted by creation time, so both come off its front."""
        client = self._store.client
        async with client.pipeline(transaction=False) as pipe:
            pipe.zcount(space.index, "-inf", self._cutoff(policy))
            pipe.zcard(space.index)
            stale, total = await pipe.execute()
        drop = max(int(stale), int(total) - policy.max_entries)
        if drop > 0:
            oldest = await client.zrange(space.index, 0, drop - 1)
            await self._forget(space, [self.text(d) for d in oldest if isinstance(d, str | bytes)])

    async def _forget(self, space: CacheSpace, digests: list[str]) -> None:
        if not digests:
            return
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.zrem(space.index, *digests)
            pipe.hdel(space.vectors, *digests)
            pipe.hdel(space.hits, *digests)
            pipe.delete(*(space.entry(d) for d in digests))
            pipe.incr(space.version)
            await pipe.execute()

    @staticmethod
    def text(value: str | bytes) -> str:
        """The client decodes replies to str; this only keeps the types honest."""
        return value.decode("utf-8", "replace") if isinstance(value, bytes) else value

    @staticmethod
    def _count(values: dict[str, str], key: str) -> int:
        try:
            return max(0, int(values.get(key) or 0))
        except ValueError:
            return 0


class CacheLookup:
    """The cache's view of one first message: look it up, or store its answer.

    Nothing here raises. A Redis or data problem is logged and the pipeline
    simply goes on to the model.
    """

    def __init__(
        self,
        cache: AnswerCache,
        space: CacheSpace,
        policy: CachePolicy,
        digest: str,
        question: str,
    ) -> None:
        self._cache = cache
        self._space = space
        self._policy = policy
        self._digest = digest
        self._question = question

    @property
    def digest(self) -> str:
        return self._digest

    async def exact(self) -> CachedAnswer | None:
        """The answer stored for this very question (after normalising)."""
        try:
            entry = await self._cache.fetch(self._space, self._digest, self._policy)
            if entry is None:
                return None
            await self._cache.record_hit(self._space, self._digest)
        except Exception as exc:
            logger.warning("answer cache lookup failed: %s", type(exc).__name__)
            return None
        return CachedAnswer(entry.reply, CacheHit(match=CacheMatch.EXACT, similarity=1.0))

    async def similar(self, vector: list[float] | None, model: str) -> CachedAnswer | None:
        """The answer of a differently worded question at least as similar as
        the bot's threshold. Counts a miss when there is none."""
        try:
            found = await self._near(vector, model)
            if found is None:
                await self._cache.record_miss(self._space)
            return found
        except Exception as exc:
            logger.warning("answer cache lookup failed: %s", type(exc).__name__)
            return None

    async def store(self, reply: RoutedReply, vector: list[float] | None, model: str) -> bool:
        """Keep an answer for next time. Only plain answers are ever kept."""
        if reply.label is not ReplyLabel.ANSWERED or not reply.text.strip():
            return False
        try:
            entry = CachedEntry(
                question=self._question[: AnswerCache.QUESTION_CHARS],
                reply=reply.model_copy(update={"events": []}),
                created_at=self._cache.now(),
            )
            encoded = VectorCodec.encode(model, vector) if vector else None
            return await self._cache.save(self._space, self._policy, self._digest, entry, encoded)
        except Exception as exc:
            logger.warning("answer cache store failed: %s", type(exc).__name__)
            return False

    async def _near(self, vector: list[float] | None, model: str) -> CachedAnswer | None:
        if not vector:
            return None
        nearest = await self._cache.nearest(self._space, vector, model)
        if nearest is None:
            return None
        digest, score = nearest
        if score < self._policy.threshold:
            return None
        entry = await self._cache.fetch(self._space, digest, self._policy)
        if entry is None:
            return None
        await self._cache.record_hit(self._space, digest)
        similarity = max(-1.0, min(1.0, round(score, 4)))
        return CachedAnswer(entry.reply, CacheHit(match=CacheMatch.SEMANTIC, similarity=similarity))
