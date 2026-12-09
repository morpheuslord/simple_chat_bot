"""Stand-ins for types other workstreams own (W5 abuse, W3 screening).

They mirror the shapes in the build contract (section 5) so the pipeline can be
built and tested before those packages land. Once W3 and W5 are merged, the
imports switch to the real classes and this module goes.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class ScoringEvent(StrEnum):
    """Abuse scoring events (owned by W5 in `scb_core.abuse`)."""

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


class ScreenResult(BaseModel):
    """Result of a sensitivity scan (owned by W3 in `scb_core.screening`)."""

    flagged: bool
    reasons: list[str] = Field(default_factory=list)
