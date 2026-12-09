from __future__ import annotations

import asyncio

import pytest
from scb_api.security.challenges import ChallengeService
from scb_api.security.sessions import AdvanceStatus, HistoryTurn, SessionService
from scb_core.clock import FrozenClock
from scb_core.redis_store import RedisStore

IDLE, ABSOLUTE = 600, 1800


class TestChallenges:
    async def test_issue_then_consume_once(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = ChallengeService(redis_store, clock)
        issued = await service.issue("b_1", "iph", "uah", "https://www.example.com", 120)
        assert issued.challenge_id != issued.nonce
        got = await service.consume(issued.challenge_id)
        assert got == issued
        assert await service.consume(issued.challenge_id) is None

    async def test_parallel_consume_only_one_wins(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = ChallengeService(redis_store, clock)
        issued = await service.issue("b_1", "iph", "uah", "https://a.example", 120)
        results = await asyncio.gather(*(service.consume(issued.challenge_id) for _ in range(20)))
        assert sum(r is not None for r in results) == 1

    async def test_expiry_follows_the_clock(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = ChallengeService(redis_store, clock)
        issued = await service.issue("b_1", "iph", "uah", "https://a.example", 120)
        clock.advance(121)
        got = await service.consume(issued.challenge_id)
        assert got is not None and got.is_expired(clock.now().timestamp())

    async def test_redis_key_outlives_the_ttl(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        issued = await ChallengeService(redis_store, clock).issue("b", "i", "u", "o", 120)
        ttl = await redis_store.client.ttl(f"scb:challenge:{issued.challenge_id}")
        assert 120 < ttl <= 240

    @pytest.mark.parametrize(
        "bad_id",
        ["", "short", "*" * 30, "a" * 65, "../../etc/passwd", "abc def ghi jkl mno", "é" * 20],
    )
    async def test_hostile_ids_are_unknown(
        self, redis_store: RedisStore, clock: FrozenClock, bad_id: str
    ) -> None:
        assert await ChallengeService(redis_store, clock).consume(bad_id) is None

    async def test_corrupted_value_is_unknown(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        await redis_store.client.set("scb:challenge:" + "a" * 20, "{not json")
        assert await ChallengeService(redis_store, clock).consume("a" * 20) is None


async def new_session(service: SessionService, budget: int = 3) -> str:
    record = await service.create("b_1", "iph", "uah", "https://www.example.com", budget, ABSOLUTE)
    return record.sid


async def advance(
    service: SessionService,
    sid: str,
    seq: int,
    reverify_after: float | None = None,
    over: dict[str, str] | None = None,
) -> AdvanceStatus:
    args = {"bot_id": "b_1", "ip_hash": "iph", "ua_hash": "uah"} | (over or {})
    result = await service.advance(
        sid,
        seq,
        idle_ttl_s=IDLE,
        absolute_ttl_s=ABSOLUTE,
        reverify_after=reverify_after,
        **args,
    )
    return result.status


class TestSessions:
    async def test_messages_consume_budget_in_order(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service, budget=2)
        first = await service.advance(
            sid,
            1,
            bot_id="b_1",
            ip_hash="iph",
            ua_hash="uah",
            idle_ttl_s=IDLE,
            absolute_ttl_s=ABSOLUTE,
        )
        assert first.status is AdvanceStatus.OK
        assert first.messages_left == 1
        assert first.parent_origin == "https://www.example.com"
        assert await advance(service, sid, 2) is AdvanceStatus.OK
        assert await advance(service, sid, 3) is AdvanceStatus.EXHAUSTED

    @pytest.mark.parametrize("seq", [0, -1, 2, 5, 10**9])
    async def test_wrong_first_seq(
        self, redis_store: RedisStore, clock: FrozenClock, seq: int
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service)
        assert await advance(service, sid, seq) is AdvanceStatus.BAD_SEQ
        assert await advance(service, sid, 1) is AdvanceStatus.OK

    async def test_replay_is_bad_seq(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service)
        assert await advance(service, sid, 1) is AdvanceStatus.OK
        assert await advance(service, sid, 1) is AdvanceStatus.BAD_SEQ

    async def test_parallel_same_seq_only_one_wins(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service, budget=10)
        results = await asyncio.gather(*(advance(service, sid, 1) for _ in range(25)))
        assert results.count(AdvanceStatus.OK) == 1
        assert results.count(AdvanceStatus.BAD_SEQ) == 24

    async def test_idle_expiry(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service)
        clock.advance(IDLE - 1)
        assert await advance(service, sid, 1) is AdvanceStatus.OK
        clock.advance(IDLE + 1)
        assert await advance(service, sid, 2) is AdvanceStatus.EXPIRED
        assert await advance(service, sid, 2) is AdvanceStatus.MISSING

    async def test_absolute_expiry_even_when_active(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service, budget=100)
        statuses = []
        for seq in range(1, 6):
            clock.advance(IDLE - 10)
            statuses.append(await advance(service, sid, seq))
        ok, expired, missing = AdvanceStatus.OK, AdvanceStatus.EXPIRED, AdvanceStatus.MISSING
        assert statuses == [ok, ok, ok, expired, missing]

    async def test_unknown_session_is_missing(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        assert await advance(service, "nope", 1) is AdvanceStatus.MISSING

    @pytest.mark.parametrize(
        "over", [{"bot_id": "b_2"}, {"ip_hash": "other"}, {"ua_hash": "other"}]
    )
    async def test_binding_mismatch(
        self, redis_store: RedisStore, clock: FrozenClock, over: dict[str, str]
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service)
        assert await advance(service, sid, 1, over=over) is AdvanceStatus.MISMATCH

    async def test_forced_reverify_ends_older_sessions_only(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        old = await new_session(service)
        clock.advance(5)
        stamp = clock.now().timestamp()
        new = await new_session(service)
        assert await advance(service, old, 1, reverify_after=stamp) is AdvanceStatus.STALE
        assert await advance(service, old, 1) is AdvanceStatus.MISSING
        assert await advance(service, new, 1, reverify_after=stamp) is AdvanceStatus.OK

    async def test_history_is_trimmed_and_ended(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        sid = await new_session(service)
        for i in range(6):
            await service.remember(sid, HistoryTurn(user=f"q{i}", bot=f"a{i}"), keep=4, ttl_s=60)
        assert [t.user for t in await service.history(sid)] == ["q2", "q3", "q4", "q5"]
        await service.end(sid)
        assert await service.history(sid) == []
        assert await advance(service, sid, 1) is AdvanceStatus.MISSING

    async def test_history_skips_garbage(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        service = SessionService(redis_store, clock)
        await redis_store.client.rpush("scb:session:s:hist", "junk", '{"user":"a","bot":"b"}')
        assert await service.history("s") == [HistoryTurn(user="a", bot="b")]

    async def test_zero_keep_drops_history(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        service = SessionService(redis_store, clock)
        await service.remember("s", HistoryTurn(user="a", bot="b"), keep=0, ttl_s=60)
        assert await service.history("s") == []

    async def test_no_raw_ip_in_redis(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        service = SessionService(redis_store, clock)
        await service.create("b_1", "hash", "uah", "https://x.example", 3, ABSOLUTE)
        for key in await redis_store.client.keys("*"):
            values = await redis_store.client.hgetall(key)
            assert "203.0.113" not in str(values)
