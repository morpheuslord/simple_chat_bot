"""Scoring events and the points each one is worth for a given bot."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from scb_core.bots import ScoreWeights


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


class EventWeights:
    """Points per event: the spec defaults (``ScoreWeights``), overridden per bot.

    Overrides are clamped to 0..MAX_POINTS so a bad config can never lower
    a score, and unknown event names or non-integer values are ignored.
    """

    MAX_POINTS = 1000

    def __init__(self, overrides: Mapping[str, object] | None = None) -> None:
        self._points = {event: ScoreWeights.DEFAULTS[event.value] for event in ScoringEvent}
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
