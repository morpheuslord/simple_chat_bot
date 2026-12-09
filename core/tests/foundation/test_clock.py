from datetime import UTC, datetime, timedelta, timezone

import pytest
from scb_core.clock import Clock, FrozenClock


class TestSystemClock:
    def test_now_is_timezone_aware_utc(self) -> None:
        now = Clock().now()
        assert now.tzinfo is not None
        assert now.utcoffset() == timedelta(0)

    def test_now_moves_forward(self) -> None:
        clock = Clock()
        first = clock.now()
        assert clock.now() >= first


class TestFrozenClock:
    def test_defaults_to_a_fixed_utc_instant(self) -> None:
        clock = FrozenClock()
        assert clock.now() == clock.now()
        assert clock.now().tzinfo is not None

    def test_starts_at_given_instant(self) -> None:
        start = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert FrozenClock(start).now() == start

    def test_converts_other_timezones_to_utc(self) -> None:
        start = datetime(2026, 1, 2, 5, 0, tzinfo=timezone(timedelta(hours=2)))
        now = FrozenClock(start).now()
        assert now == start
        assert now.utcoffset() == timedelta(0)

    def test_rejects_naive_datetimes(self) -> None:
        with pytest.raises(ValueError, match="timezone"):
            FrozenClock(datetime(2026, 1, 1))

    def test_advance_moves_time(self) -> None:
        clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
        clock.advance(90)
        assert clock.now() == datetime(2026, 1, 1, 0, 1, 30, tzinfo=UTC)
        clock.advance(0.5)
        assert clock.now() == datetime(2026, 1, 1, 0, 1, 30, 500000, tzinfo=UTC)

    def test_advance_accepts_timedelta(self) -> None:
        clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
        clock.advance(timedelta(days=1))
        assert clock.now() == datetime(2026, 1, 2, tzinfo=UTC)

    def test_advance_refuses_to_go_backwards(self) -> None:
        clock = FrozenClock()
        with pytest.raises(ValueError, match="backwards"):
            clock.advance(-1)

    def test_set_jumps_to_an_instant(self) -> None:
        clock = FrozenClock()
        target = datetime(2030, 6, 1, tzinfo=UTC)
        clock.set(target)
        assert clock.now() == target

    def test_set_rejects_naive_datetimes(self) -> None:
        with pytest.raises(ValueError, match="timezone"):
            FrozenClock().set(datetime(2030, 6, 1))

    def test_is_a_clock(self) -> None:
        assert isinstance(FrozenClock(), Clock)
