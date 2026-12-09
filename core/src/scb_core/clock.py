"""Time source for the whole platform.

Code asks a Clock for the time instead of calling datetime.now() directly,
so tests can freeze and move time with FrozenClock.
"""

from datetime import UTC, datetime, timedelta


class Clock:
    """The real wall clock, always in UTC."""

    def now(self) -> datetime:
        """Return the current time as a timezone-aware UTC datetime."""
        return datetime.now(UTC)


class FrozenClock(Clock):
    """A clock that only moves when a test tells it to."""

    DEFAULT_START = datetime(2026, 1, 1, tzinfo=UTC)

    def __init__(self, start: datetime | None = None) -> None:
        self._now = self._to_utc(start or self.DEFAULT_START)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float | timedelta) -> None:
        """Move time forward by a number of seconds or a timedelta."""
        step = seconds if isinstance(seconds, timedelta) else timedelta(seconds=seconds)
        if step < timedelta(0):
            raise ValueError("a frozen clock cannot go backwards")
        self._now += step

    def set(self, instant: datetime) -> None:
        """Jump straight to a given instant."""
        self._now = self._to_utc(instant)

    @staticmethod
    def _to_utc(instant: datetime) -> datetime:
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("clock times must carry a timezone")
        return instant.astimezone(UTC)
