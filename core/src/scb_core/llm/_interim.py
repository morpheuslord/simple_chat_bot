"""Stand-ins for types other workstreams own (W3 screening).

They mirror the shapes in the build contract (section 5) so the pipeline can be
built and tested before those packages land. Once W3 is merged, the
imports switch to the real classes and this module goes.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ScreenResult(BaseModel):
    """Result of a sensitivity scan (owned by W3 in `scb_core.screening`)."""

    flagged: bool
    reasons: list[str] = Field(default_factory=list)
