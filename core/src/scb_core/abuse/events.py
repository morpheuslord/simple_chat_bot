"""Scoring events and the points each one is worth for a given bot."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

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


class SignalStrength(StrEnum):
    """How much an event says about intent.

    - ``soft``: an opinion about the content (off topic, sensitive, not in the
      knowledge, sending too fast). Curious or analytical visitors trip these
      all the time, so on their own they can slow a visitor down but never ban.
    - ``medium``: content that looks hostile (abusive, prompt injection). A
      researcher can trigger these by accident, so they ban only when repeated.
    - ``hard``: technical tampering with the protocol (forged tokens or
      headers, failed human checks). A normal browser never does this.
    """

    SOFT = "soft"
    MEDIUM = "medium"
    HARD = "hard"


STRENGTH: dict[ScoringEvent, SignalStrength] = {
    ScoringEvent.OFF_TOPIC: SignalStrength.SOFT,
    ScoringEvent.SENSITIVE: SignalStrength.SOFT,
    ScoringEvent.NOT_IN_KNOWLEDGE: SignalStrength.SOFT,
    ScoringEvent.RATE_LIMITED: SignalStrength.SOFT,
    ScoringEvent.ABUSIVE: SignalStrength.MEDIUM,
    ScoringEvent.INJECTION: SignalStrength.MEDIUM,
    ScoringEvent.FAILED_VERIFICATION: SignalStrength.HARD,
    ScoringEvent.HEADER_MISMATCH: SignalStrength.HARD,
    ScoringEvent.PROTOCOL_VIOLATION: SignalStrength.HARD,
    ScoringEvent.TAMPERING: SignalStrength.HARD,
}


class BanSignal(BaseModel):
    """One scored event kept as evidence: what happened, how strong, how many points."""

    model_config = ConfigDict(frozen=True)

    event: ScoringEvent
    strength: SignalStrength
    points: float
    at: datetime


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
