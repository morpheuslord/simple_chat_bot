"""Chat sessions in Redis: sequence numbers, message budget, expiry and history."""

from __future__ import annotations

import secrets
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, ValidationError
from scb_core.clock import Clock
from scb_core.redis_store import RedisStore


class SessionRecord(BaseModel):
    """A freshly created session."""

    model_config = ConfigDict(frozen=True)

    sid: str
    bot_id: str
    ip_hash: str
    ua_hash: str
    parent_origin: str
    created_at: float
    messages_left: int


class AdvanceStatus(StrEnum):
    """Outcome of trying to use a session for one more message."""

    OK = "ok"
    MISSING = "missing"
    EXPIRED = "expired"
    STALE = "stale"
    MISMATCH = "mismatch"
    BAD_SEQ = "bad_seq"
    EXHAUSTED = "exhausted"


class SessionAdvance(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: AdvanceStatus
    messages_left: int = 0
    parent_origin: str | None = None
    created_at: float | None = None


class HistoryTurn(BaseModel):
    """One visitor message and the reply that was sent for it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user: str
    bot: str


class SessionService:
    """Creates sessions and moves them forward one message at a time.

    Every check that must not race (sequence number, budget, idle and
    absolute expiry, forced re-verify) runs inside one Lua script, so two
    parallel requests with the same sequence number can never both pass.
    """

    _ADVANCE = """
if redis.call('EXISTS', KEYS[1]) == 0 then return {'missing'} end
local f = redis.call('HMGET', KEYS[1],
  'bot', 'ip', 'ua', 'created', 'seen', 'seq', 'left', 'origin')
local now = tonumber(ARGV[1])
local created = tonumber(f[4])
if now - tonumber(f[5]) > tonumber(ARGV[6]) or now - created > tonumber(ARGV[7]) then
  redis.call('DEL', KEYS[1], KEYS[2])
  return {'expired'}
end
if created < tonumber(ARGV[8]) then
  redis.call('DEL', KEYS[1], KEYS[2])
  return {'stale'}
end
if f[1] ~= ARGV[5] or f[2] ~= ARGV[3] or f[3] ~= ARGV[4] then return {'mismatch'} end
if tonumber(ARGV[2]) ~= tonumber(f[6]) + 1 then return {'bad_seq'} end
local left = tonumber(f[7])
if left <= 0 then return {'exhausted'} end
left = left - 1
redis.call('HSET', KEYS[1], 'seq', ARGV[2], 'left', left, 'seen', ARGV[1])
local ttl = math.min(tonumber(ARGV[6]), tonumber(ARGV[7]) - (now - created))
ttl = math.max(1, math.ceil(ttl))
redis.call('EXPIRE', KEYS[1], ttl)
if redis.call('EXISTS', KEYS[2]) == 1 then redis.call('EXPIRE', KEYS[2], ttl) end
return {'ok', tostring(left), f[8], tostring(created)}
"""

    MAX_SEQ = 1_000_000

    def __init__(self, store: RedisStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._advance = store.client.register_script(self._ADVANCE)

    async def create(
        self,
        bot_id: str,
        ip_hash: str,
        ua_hash: str,
        parent_origin: str,
        budget: int,
        absolute_ttl_s: int,
    ) -> SessionRecord:
        record = SessionRecord(
            sid=secrets.token_urlsafe(24),
            bot_id=bot_id,
            ip_hash=ip_hash,
            ua_hash=ua_hash,
            parent_origin=parent_origin,
            created_at=self._clock.now().timestamp(),
            messages_left=max(0, budget),
        )
        key = self._key(record.sid)
        stamp = repr(record.created_at)
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.hset(
                key,
                mapping={
                    "bot": bot_id,
                    "ip": ip_hash,
                    "ua": ua_hash,
                    "origin": parent_origin,
                    "created": stamp,
                    "seen": stamp,
                    "seq": 0,
                    "left": record.messages_left,
                },
            )
            pipe.expire(key, absolute_ttl_s)
            await pipe.execute()
        return record

    async def advance(
        self,
        sid: str,
        seq: int,
        *,
        bot_id: str,
        ip_hash: str,
        ua_hash: str,
        idle_ttl_s: int,
        absolute_ttl_s: int,
        reverify_after: float | None = None,
    ) -> SessionAdvance:
        """Use the session for message number ``seq``, atomically."""
        if not 1 <= seq <= self.MAX_SEQ:
            return SessionAdvance(status=AdvanceStatus.BAD_SEQ)
        reply = await self._advance(
            keys=[self._key(sid), self._history_key(sid)],
            args=[
                repr(self._clock.now().timestamp()),
                seq,
                ip_hash,
                ua_hash,
                bot_id,
                idle_ttl_s,
                absolute_ttl_s,
                repr(reverify_after if reverify_after is not None else 0.0),
            ],
        )
        values = [self._text(item) for item in reply]
        status = AdvanceStatus(values[0])
        if status is not AdvanceStatus.OK:
            return SessionAdvance(status=status)
        return SessionAdvance(
            status=status,
            messages_left=int(values[1]),
            parent_origin=values[2],
            created_at=float(values[3]),
        )

    async def history(self, sid: str) -> list[HistoryTurn]:
        """Recent turns, oldest first. Unreadable entries are dropped."""
        turns: list[HistoryTurn] = []
        for raw in await self._store.client.lrange(self._history_key(sid), 0, -1):
            try:
                turns.append(HistoryTurn.model_validate_json(raw))
            except ValidationError:
                continue
        return turns

    async def remember(self, sid: str, turn: HistoryTurn, keep: int, ttl_s: int) -> None:
        """Append a turn and keep only the last ``keep`` of them."""
        key = self._history_key(sid)
        if keep <= 0:
            await self._store.client.delete(key)
            return
        async with self._store.client.pipeline(transaction=True) as pipe:
            pipe.rpush(key, turn.model_dump_json())
            pipe.ltrim(key, -keep, -1)
            pipe.expire(key, max(1, ttl_s))
            await pipe.execute()

    async def exists(self, sid: str) -> bool:
        return bool(await self._store.client.exists(self._key(sid)))

    async def end(self, sid: str) -> None:
        await self._store.client.delete(self._key(sid), self._history_key(sid))

    def _key(self, sid: str) -> str:
        return self._store.key("session", sid)

    def _history_key(self, sid: str) -> str:
        return self._store.key("session", sid, "hist")

    @staticmethod
    def _text(value: object) -> str:
        return value.decode() if isinstance(value, bytes) else str(value)
