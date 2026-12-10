"""Per-bot configuration, stored as JSON in ``bots.config``.

Every field has a default from the design spec, so ``BotConfig()`` is a
complete, working configuration. Unknown fields are rejected to catch typos.
"""

import re
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    field_validator,
)

ShortText = Annotated[str, StringConstraints(max_length=200)]
MessageText = Annotated[str, StringConstraints(max_length=1000)]
HexColour = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Count = Annotated[int, Field(strict=True)]
# One line of visitor-facing text: trimmed, with no newlines or control characters.
OneLine = StringConstraints(strip_whitespace=True, pattern=r"^[^\x00-\x1f\x7f]*$")


class ConfigModel(BaseModel):
    """Base for config models: strict about unknown fields."""

    model_config = ConfigDict(extra="forbid")


class RegexList:
    """Validates a list of admin-supplied regular expressions."""

    MAX_PATTERN_LENGTH = 200

    @classmethod
    def check(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if len(pattern) > cls.MAX_PATTERN_LENGTH:
                raise ValueError(f"patterns may be at most {cls.MAX_PATTERN_LENGTH} characters")
            try:
                re.compile(pattern)
            except re.error as error:
                raise ValueError(f"not a valid regular expression: {error}") from None
        return patterns


PatternList = Annotated[list[str], Field(max_length=100), AfterValidator(RegexList.check)]
TextList = Annotated[list[ShortText], Field(max_length=100)]


class CtaLink(ConfigModel):
    """A call-to-action link the bot may suggest, e.g. "Book a demo"."""

    label: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    # Only https:// and mailto: links; never javascript:, data: or plain http.
    url: Annotated[
        str,
        StringConstraints(
            max_length=2000, pattern=r"^(https://[^\s/?#]+\S*|mailto:[^\s@]+@[^\s@]+)$"
        ),
    ]


class BotColors(ConfigModel):
    """Brand colours. The optional ones are derived by the widget when left as None."""

    accent: HexColour = "#2563EB"
    background: HexColour = "#FFFFFF"
    text: HexColour = "#111827"
    user_bubble: HexColour | None = None
    bot_bubble: HexColour | None = None
    header_background: HexColour | None = None


class LookTypography(ConfigModel):
    """Installed system font stacks only; the embed CSP loads no web fonts."""

    font: Literal["system", "humanist", "geometric", "serif", "mono", "rounded"] = "system"
    size: Annotated[Count, Field(ge=13, le=17)] = 15


class LookShape(ConfigModel):
    panel_radius: Annotated[Count, Field(ge=0, le=28)] = 20
    bubble_radius: Annotated[Count, Field(ge=0, le=28)] = 18
    message_style: Literal["bubbles", "flat"] = "bubbles"
    density: Literal["compact", "comfortable"] = "comfortable"
    shadow: Literal["none", "soft", "strong"] = "soft"


class LookPanel(ConfigModel):
    """Size of the open chat, and how far the widget sits from the screen corner."""

    width: Annotated[Count, Field(ge=320, le=480)] = 380
    height: Annotated[Count, Field(ge=420, le=720)] = 588
    offset_x: Annotated[Count, Field(ge=8, le=64)] = 24
    offset_y: Annotated[Count, Field(ge=8, le=64)] = 24


class LookHeader(ConfigModel):
    style: Literal["solid", "gradient", "minimal"] = "gradient"
    # The line under the title; empty hides it.
    subtitle: Annotated[str, OneLine, StringConstraints(max_length=80)] = (
        "Usually replies instantly"
    )
    show_avatar: StrictBool = True


class LookLauncher(ConfigModel):
    shape: Literal["circle", "rounded-square", "pill"] = "circle"
    size: Annotated[Count, Field(ge=44, le=72)] = 56
    # Shown next to the icon on the pill shape only.
    label: Annotated[str, OneLine, StringConstraints(max_length=24)] = ""
    # Used when no bubble icon image is uploaded.
    icon: Literal["chat", "sparkle", "help", "headset"] = "chat"
    # A short note that pops up beside the closed launcher; off when empty or delay 0.
    teaser: Annotated[str, OneLine, StringConstraints(max_length=140)] = ""
    teaser_delay_s: Annotated[Count, Field(ge=0, le=120)] = 0


StarterQuestion = Annotated[str, OneLine, StringConstraints(min_length=1, max_length=80)]


class BotLook(ConfigModel):
    title: ShortText = "Chat with us"
    logo_media_id: UUID | None = None
    # Image on the closed chat bubble; the widget's default icon when None.
    bubble_icon_media_id: UUID | None = None
    bubble_position: Literal["bottom-right", "bottom-left"] = "bottom-right"
    colors: BotColors = Field(default_factory=BotColors)
    greeting: MessageText = "Hi! Ask me anything about our product."
    placeholder: ShortText = "Type your question..."
    privacy_notice: MessageText = (
        "Messages and your IP address are logged to run and protect this chat."
    )
    theme: Literal["light", "dark", "auto"] = "auto"
    typography: LookTypography = Field(default_factory=LookTypography)
    shape: LookShape = Field(default_factory=LookShape)
    panel: LookPanel = Field(default_factory=LookPanel)
    header: LookHeader = Field(default_factory=LookHeader)
    launcher: LookLauncher = Field(default_factory=LookLauncher)
    # Suggested first questions, sent as the visitor's own message when clicked.
    starter_questions: Annotated[list[StarterQuestion], Field(max_length=4)] = Field(
        default_factory=list
    )


class BotLimits(ConfigModel):
    max_message_chars: Annotated[Count, Field(ge=1, le=4000)] = 500
    messages_per_session: Annotated[Count, Field(ge=1, le=1000)] = 10
    bot_messages_per_minute: Annotated[Count, Field(ge=1, le=100_000)] = 60
    daily_spend_cap_usd: Annotated[
        Decimal, Field(ge=0, le=100_000, decimal_places=2, allow_inf_nan=False)
    ] = Decimal("2.00")
    history_turns: Annotated[Count, Field(ge=0, le=50)] = 4
    max_output_tokens: Annotated[Count, Field(ge=16, le=16_000)] = 400
    answer_timeout_s: Annotated[Count, Field(ge=1, le=120)] = 15

    @field_validator("daily_spend_cap_usd")
    @classmethod
    def _two_decimal_places(cls, value: Decimal) -> Decimal:
        # Keep two decimal places so the stored JSON always reads like money.
        return value.quantize(Decimal("0.01"))


class BotCache(ConfigModel):
    """The answer cache: repeated first questions are answered without a model call.

    `similarity_threshold` is the cosine similarity a question needs to reuse
    the answer of a differently worded one. Entries live `ttl_hours` (never
    longer than the install's request-log retention), and at most
    `max_entries` are kept, the oldest dropped first.
    """

    enabled: StrictBool = True
    similarity_threshold: Annotated[
        float, Field(strict=True, ge=0.85, le=0.99, allow_inf_nan=False)
    ] = 0.95
    ttl_hours: Annotated[Count, Field(ge=1, le=720)] = 168
    max_entries: Annotated[Count, Field(ge=10, le=1000)] = 500


class BotSales(ConfigModel):
    cta_links: Annotated[list[CtaLink], Field(max_length=10)] = Field(default_factory=list)
    contact: ShortText = ""


class ModelRef(ConfigModel):
    provider_id: UUID
    model_name: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class BotModels(ConfigModel):
    answer: ModelRef
    judge: ModelRef
    fallback: ModelRef | None = None


class BotMessages(ConfigModel):
    """Fixed replies. For every label except ``answered`` the bot sends one of these."""

    greeting: MessageText = "Hi! Ask me anything about our product."
    refusal: MessageText = "Sorry, I can only help with questions about our product and services."
    deflection: MessageText = (
        "That's not something I can go into here, but our team will be happy to help."
    )
    not_in_knowledge: MessageText = "I don't have that information. Our team will be happy to help."
    unavailable: MessageText = "Chat is unavailable right now. Please try again later."
    pleasantry_replies: Annotated[dict[ShortText, MessageText], Field(max_length=20)] = Field(
        default_factory=lambda: {
            "greeting": "Hello! How can I help you today?",
            "thanks": "You're welcome! Is there anything else I can help with?",
            "goodbye": "Thanks for stopping by. Goodbye!",
        }
    )


class ScoreWeights:
    """Default points per abuse event (spec section 9)."""

    DEFAULTS: dict[str, int] = {  # noqa: RUF012
        "off_topic": 2,
        "sensitive": 3,
        "not_in_knowledge": 0,
        "rate_limited": 3,
        "failed_verification": 4,
        "header_mismatch": 5,
        "protocol_violation": 5,
        "abusive": 6,
        "injection": 8,
        "tampering": 10,
    }

    @classmethod
    def defaults(cls) -> dict[str, int]:
        return dict(cls.DEFAULTS)


EventName = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Weight = Annotated[Count, Field(ge=0, le=1000)]


class BotConfig(ConfigModel):
    persona: Annotated[str, StringConstraints(max_length=2000)] = (
        "a knowledgeable, friendly technical salesperson"
    )
    purpose: Annotated[str, StringConstraints(max_length=4000)] = ""
    instructions: Annotated[str, StringConstraints(max_length=8000)] = ""
    # Let answers include small Mermaid diagrams, drawn by the chat widget.
    diagrams: StrictBool = True
    restricted_topics: TextList = Field(default_factory=list)
    restricted_patterns: PatternList = Field(default_factory=list)
    look: BotLook = Field(default_factory=BotLook)
    limits: BotLimits = Field(default_factory=BotLimits)
    sales: BotSales = Field(default_factory=BotSales)
    models: BotModels | None = None
    messages: BotMessages = Field(default_factory=BotMessages)
    score_weights: Annotated[dict[EventName, Weight], Field(max_length=50)] = Field(
        default_factory=ScoreWeights.defaults
    )
    extra_injection_patterns: PatternList = Field(default_factory=list)
    cache: BotCache = Field(default_factory=BotCache)
