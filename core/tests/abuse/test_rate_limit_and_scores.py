from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from scb_core.abuse.rate_limit import RateLimiter
from scb_core.abuse.scores import ScoreKeeper
from scb_core.clock import FrozenClock
from scb_core.redis_store import RedisStore


class TestRateLimiter:
    async def test_allows_up_to_limit_then_blocks(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        limiter = RateLimiter(redis_store, clock)
        results = [await limiter.hit("chat", "ip1", 3, 600) for _ in range(5)]
        assert [r.allowed for r in results] == [True, True, True, False, False]
        assert results[-1].count == 5
        assert 1 <= results[-1].retry_after_s <= 600

    async def test_new_window_resets(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        limiter = RateLimiter(redis_store, clock)
        for _ in range(3):
            await limiter.hit("chat", "ip1", 2, 60)
        clock.advance(61)
        assert (await limiter.hit("chat", "ip1", 2, 60)).allowed

    async def test_subjects_and_kinds_are_separate(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        limiter = RateLimiter(redis_store, clock)
        assert (await limiter.hit("chat", "a", 1, 60)).allowed
        assert (await limiter.hit("chat", "b", 1, 60)).allowed
        assert (await limiter.hit("challenge", "a", 1, 60)).allowed
        assert not (await limiter.hit("chat", "a", 1, 60)).allowed

    async def test_concurrent_hits_are_counted_exactly(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        limiter = RateLimiter(redis_store, clock)
        results = await asyncio.gather(*(limiter.hit("chat", "x", 5, 600) for _ in range(40)))
        assert sum(r.allowed for r in results) == 5

    async def test_window_keys_expire(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        await RateLimiter(redis_store, clock).hit("chat", "ip", 1, 30)
        keys = await redis_store.client.keys("*rate*")
        assert len(keys) == 1
        assert 0 < await redis_store.client.ttl(keys[0]) <= 31

    @pytest.mark.parametrize(("limit", "window"), [(0, 60), (5, 0), (-1, -1)])
    async def test_absurd_limits_refused(
        self, redis_store: RedisStore, clock: FrozenClock, limit: int, window: int
    ) -> None:
        with pytest.raises(ValueError):
            await RateLimiter(redis_store, clock).hit("chat", "ip", limit, window)


class TestScoreKeeper:
    async def test_unknown_network_scores_zero(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        assert await ScoreKeeper(redis_store, clock).current("nobody") == 0.0

    async def test_points_add_up(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 5)
        assert await keeper.add("ip", 8) == pytest.approx(13)
        assert await keeper.current("ip") == pytest.approx(13)

    async def test_score_halves_every_half_life(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 40)
        clock.advance(3600)
        assert await keeper.current("ip") == pytest.approx(20, rel=1e-4)
        clock.advance(3600)
        assert await keeper.add("ip", 0) == pytest.approx(10, rel=1e-4)
        clock.advance(7200)
        assert await keeper.current("ip") == pytest.approx(2.5, rel=1e-4)

    async def test_decay_then_add(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 30)
        clock.advance(1800)
        assert await keeper.add("ip", 10) == pytest.approx(30 * 0.5**0.5 + 10, rel=1e-4)

    async def test_custom_half_life(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 16, half_life_s=60)
        clock.advance(120)
        assert await keeper.current("ip", half_life_s=60) == pytest.approx(4, rel=1e-4)

    async def test_long_idle_score_reaches_zero(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 35)
        clock.advance(3600 * 40)
        assert await keeper.current("ip") == 0.0

    async def test_clock_going_backwards_does_not_inflate(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 10)
        clock.set(clock.now() - timedelta(hours=1))
        assert await keeper.add("ip", 0) == pytest.approx(10)

    async def test_concurrent_adds_are_atomic(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await asyncio.gather(*(keeper.add("ip", 1) for _ in range(50)))
        assert await keeper.current("ip") == pytest.approx(50)

    async def test_clear(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 99)
        await keeper.clear("ip")
        assert await keeper.current("ip") == 0.0

    async def test_raw_ip_never_reaches_redis(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        await ScoreKeeper(redis_store, clock).add("abc123", 3)
        assert await redis_store.client.keys("*") == ["scb:score:abc123"]
        assert 0 < await redis_store.client.ttl("scb:score:abc123")

    @pytest.mark.parametrize(("points", "half_life"), [(-1, 3600), (1, 0), (1, -5)])
    async def test_absurd_arguments_refused(
        self, redis_store: RedisStore, clock: FrozenClock, points: float, half_life: int
    ) -> None:
        with pytest.raises(ValueError):
            await ScoreKeeper(redis_store, clock).add("ip", points, half_life_s=half_life)
