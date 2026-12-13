"""SignalLog (evidence and good replies) and ScoreKeeper's capped add."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from scb_core.abuse import BanSignal, ScoreKeeper, ScoringEvent, SignalLog, SignalStrength
from scb_core.clock import FrozenClock
from scb_core.redis_store import RedisStore


def signal(clock: FrozenClock, event: ScoringEvent = ScoringEvent.TAMPERING) -> BanSignal:
    return BanSignal(event=event, strength=SignalStrength.HARD, points=10, at=clock.now())


class TestSignalLog:
    async def test_recent_is_oldest_first(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await log.push("ip", signal(clock, ScoringEvent.TAMPERING), 3600)
        clock.advance(1)
        await log.push("ip", signal(clock, ScoringEvent.HEADER_MISMATCH), 3600)
        events = [s.event for s in await log.recent("ip", 3600)]
        assert events == [ScoringEvent.TAMPERING, ScoringEvent.HEADER_MISMATCH]
        assert await log.recent("other", 3600) == []

    async def test_keeps_at_most_fifty(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        log = SignalLog(redis_store, clock)
        for _ in range(60):
            await log.push("ip", signal(clock), 3600)
            clock.advance(1)
        kept = await log.recent("ip", 3600)
        assert len(kept) == SignalLog.KEEP == 50
        assert kept[0].at == clock.now() - timedelta(seconds=50)

    async def test_drops_signals_older_than_the_window(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await log.push("ip", signal(clock, ScoringEvent.TAMPERING), 3600)
        clock.advance(3000)
        await log.push("ip", signal(clock, ScoringEvent.ABUSIVE), 3600)
        clock.advance(1000)
        assert [s.event for s in await log.recent("ip", 3600)] == [ScoringEvent.ABUSIVE]
        assert len(await log.recent("ip", 5000)) == 2

    async def test_clear_forgets_signals_but_not_good_replies(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await log.push("ip", signal(clock), 3600)
        await log.add_good("ip")
        await log.clear("ip")
        assert await log.recent("ip", 3600) == []
        assert await log.good_replies("ip") == 1

    async def test_good_replies_count_the_last_day(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await asyncio.gather(*(log.add_good("ip") for _ in range(3)))
        clock.advance(80000)
        await log.add_good("ip")
        assert await log.good_replies("ip") == 4
        clock.advance(7000)
        assert await log.good_replies("ip") == 1
        assert await log.good_replies("other") == 0

    async def test_unreadable_entries_are_skipped(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await redis_store.client.rpush(redis_store.key("signals", "ip"), "not json")
        await log.push("ip", signal(clock), 3600)
        assert len(await log.recent("ip", 3600)) == 1

    async def test_window_must_be_positive(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        with pytest.raises(ValueError):
            await log.push("ip", signal(clock), 0)
        with pytest.raises(ValueError):
            await log.recent("ip", 0)

    async def test_soft_signals_never_push_out_hard_evidence(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        await log.push("ip", signal(clock, ScoringEvent.TAMPERING), 3600)
        for _ in range(SignalLog.KEEP + 20):
            clock.advance(1)
            soft = BanSignal(
                event=ScoringEvent.OFF_TOPIC,
                strength=SignalStrength.SOFT,
                points=0.01,
                at=clock.now(),
            )
            await log.push("ip", soft, 3600)
        kept = await log.recent("ip", 3600)
        assert len(kept) == SignalLog.KEEP
        assert kept[0].event is ScoringEvent.TAMPERING
        assert kept[1].at == clock.now() - timedelta(seconds=SignalLog.KEEP - 2)
        assert kept[-1].at == clock.now()

    async def test_a_full_list_of_hard_evidence_drops_the_new_soft_signal(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        log = SignalLog(redis_store, clock)
        for _ in range(SignalLog.KEEP):
            await log.push("ip", signal(clock), 3600)
        soft = BanSignal(
            event=ScoringEvent.OFF_TOPIC, strength=SignalStrength.SOFT, points=2, at=clock.now()
        )
        await log.push("ip", soft, 3600)
        kept = await log.recent("ip", 3600)
        assert len(kept) == SignalLog.KEEP
        assert all(s.strength is SignalStrength.HARD for s in kept)


class TestCappedAdd:
    async def test_cap_clips_the_points_added(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        assert await keeper.add_capped("ip", 25, 30) == (25, 25)
        assert await keeper.add_capped("ip", 8, 30) == (30, 5)
        assert await keeper.add_capped("ip", 8, 30) == (30, 0)

    async def test_score_above_cap_is_left_alone(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        await keeper.add("ip", 40)
        assert await keeper.add_capped("ip", 3, 30) == (40, 0)
        assert await keeper.add_capped("ip", 3, None) == (43, 3)

    async def test_concurrent_capped_adds_never_overshoot(
        self, redis_store: RedisStore, clock: FrozenClock
    ) -> None:
        keeper = ScoreKeeper(redis_store, clock)
        results = await asyncio.gather(*(keeper.add_capped("ip", 3, 30) for _ in range(40)))
        assert sum(added for _, added in results) == pytest.approx(30)
        assert await keeper.current("ip") == pytest.approx(30)

    async def test_negative_cap_refused(self, redis_store: RedisStore, clock: FrozenClock) -> None:
        with pytest.raises(ValueError):
            await ScoreKeeper(redis_store, clock).add_capped("ip", 1, -1)
