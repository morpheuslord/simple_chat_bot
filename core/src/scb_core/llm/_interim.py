"""Stand-ins for types other workstreams own (W1 bots, W5 abuse).

They mirror the shapes in the build contract (section 5) so the pipeline can be
built and tested before those packages land. Once W1 and W5 are merged, the
imports in `scb_core.pipeline` switch to the real classes and this module goes.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from uuid import UUID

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


class ModelRef(BaseModel):
    provider_id: UUID
    model_name: str


class CtaLink(BaseModel):
    label: str
    url: str


class BotLimits(BaseModel):
    max_message_chars: int = 500
    messages_per_session: int = 10
    bot_messages_per_minute: int = 60
    daily_spend_cap_usd: Decimal = Decimal("2.00")
    history_turns: int = 4
    max_output_tokens: int = 400
    answer_timeout_s: int = 15


class BotSales(BaseModel):
    cta_links: list[CtaLink] = Field(default_factory=list)
    contact: str = ""


class BotModels(BaseModel):
    answer: ModelRef
    judge: ModelRef
    fallback: ModelRef | None = None


class BotMessages(BaseModel):
    greeting: str = "Hi! How can I help?"
    refusal: str = "I can only help with questions about our product."
    deflection: str = "That's not something I can go into here, but our team can help."
    not_in_knowledge: str = "I don't have that information."
    unavailable: str = "Chat is unavailable right now. Please try again later."
    pleasantry_replies: dict[str, str] = Field(default_factory=dict)


class BotConfig(BaseModel):
    persona: str = ""
    purpose: str = ""
    instructions: str = ""
    restricted_topics: list[str] = Field(default_factory=list)
    restricted_patterns: list[str] = Field(default_factory=list)
    limits: BotLimits = Field(default_factory=BotLimits)
    sales: BotSales = Field(default_factory=BotSales)
    models: BotModels | None = None
    messages: BotMessages = Field(default_factory=BotMessages)
    score_weights: dict[str, int] = Field(default_factory=dict)
    extra_injection_patterns: list[str] = Field(default_factory=list)


class BotView(BaseModel):
    id: UUID
    public_id: str
    name: str
    enabled: bool = True
    allowed_origins: list[str] = Field(default_factory=list)
    config: BotConfig = Field(default_factory=BotConfig)


class ScreenResult(BaseModel):
    """Result of a sensitivity scan (owned by W3 in `scb_core.screening`)."""

    flagged: bool
    reasons: list[str] = Field(default_factory=list)
