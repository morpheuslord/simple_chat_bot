"""Scoring events and the points each one is worth."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class ScoringEvent(StrEnum):
    """Something a visitor did that may add to their abuse score."""

    OFF_TOPIC = "off_topic"
    SENSITIVE = "sensitive"
    NOT_IN_KNOWLEDGE = "not_in_knowledge"
    RATE_LIMITED = "rate_limited"
    FAILED_VERIFICATION = "failed_verification"
    HEADER_MISMATCH = "header_mismatch"
    PROTOCOL_VIOLATION = "protocol_violation"
    ABUSIVE = "abusive"
    INJECTION = "injection"
    TAMPERING = "tampering"


class ScoreWeights:
    """Points per event: the spec defaults, overridden per bot.

    Bot overrides are clamped to 0..MAX_POINTS so a bad config can never
    lower a score, and junk keys or values are ignored.
    """

    MAX_POINTS = 100
    DEFAULTS: Mapping[ScoringEvent, int] = MappingProxyType(
        {
            ScoringEvent.OFF_TOPIC: 2,
            ScoringEvent.SENSITIVE: 3,
            ScoringEvent.NOT_IN_KNOWLEDGE: 0,
            ScoringEvent.RATE_LIMITED: 3,
            ScoringEvent.FAILED_VERIFICATION: 4,
            ScoringEvent.HEADER_MISMATCH: 5,
            ScoringEvent.PROTOCOL_VIOLATION: 5,
            ScoringEvent.ABUSIVE: 6,
            ScoringEvent.INJECTION: 8,
            ScoringEvent.TAMPERING: 10,
        }
    )

    def __init__(self, overrides: Mapping[str, object] | None = None) -> None:
        self._points = dict(self.DEFAULTS)
        for name, value in (overrides or {}).items():
            try:
                event = ScoringEvent(name)
            except ValueError:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            self._points[event] = max(0, min(self.MAX_POINTS, value))

    def points(self, event: ScoringEvent) -> int:
        return self._points[event]
