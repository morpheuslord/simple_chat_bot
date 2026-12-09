"""Bot models, mirroring the dashboard contract."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, field_validator

from .common import ApiModel, ModelRef, MoneyIn

_ORIGIN = (
    r"^https://(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
    r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+(:[0-9]{1,5})?$"
)
Origin = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
    Field(max_length=255, pattern=_ORIGIN),
]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Text = Annotated[str, Field(max_length=2000)]
ShortList = Annotated[list[Annotated[str, Field(max_length=500)]], Field(max_length=100)]


class CtaLink(ApiModel):
    label: Annotated[str, Field(min_length=1, max_length=80)]
    url: Annotated[str, Field(max_length=2048, pattern=r"^https?://\S+$")]


class Colors(ApiModel):
    accent: Color = "#2563eb"
    background: Color = "#ffffff"
    text: Color = "#111827"


class BotLookIn(ApiModel):
    title: Annotated[str, Field(max_length=120)] = "Chat"
    logo_media_id: UUID | None = None
    bubble_icon_media_id: UUID | None = None
    bubble_position: Literal["bottom-right", "bottom-left"] = "bottom-right"
    colors: Colors = Colors()
    greeting: Text = ""
    placeholder: Annotated[str, Field(max_length=200)] = "Ask a question"
    privacy_notice: Text = ""
    theme: Literal["light", "dark", "auto"] = "auto"


class BotLimitsIn(ApiModel):
    max_message_chars: Annotated[int, Field(ge=1, le=4000)] = 500
    messages_per_session: Annotated[int, Field(ge=1, le=1000)] = 10
    bot_messages_per_minute: Annotated[int, Field(ge=1, le=100000)] = 60
    daily_spend_cap_usd: MoneyIn = Decimal("2.00")
    history_turns: Annotated[int, Field(ge=0, le=20)] = 4
    max_output_tokens: Annotated[int, Field(ge=16, le=8000)] = 400
    answer_timeout_s: Annotated[int, Field(ge=1, le=120)] = 15


class BotSalesIn(ApiModel):
    cta_links: Annotated[list[CtaLink], Field(max_length=10)] = Field(default_factory=list)
    contact: Annotated[str, Field(max_length=500)] = ""


class BotModelsIn(ApiModel):
    answer: ModelRef
    judge: ModelRef
    fallback: ModelRef | None = None


class BotMessagesIn(ApiModel):
    greeting: Text = ""
    refusal: Text = ""
    deflection: Text = ""
    not_in_knowledge: Text = ""
    unavailable: Text = ""
    pleasantry_replies: Annotated[
        dict[Annotated[str, Field(max_length=40)], Text], Field(max_length=20)
    ] = Field(default_factory=dict)


class BotConfigIn(ApiModel):
    persona: Annotated[str, Field(max_length=4000)] = ""
    purpose: Annotated[str, Field(max_length=4000)] = ""
    instructions: Annotated[str, Field(max_length=8000)] = ""
    restricted_topics: ShortList = Field(default_factory=list)
    restricted_patterns: ShortList = Field(default_factory=list)
    look: BotLookIn = BotLookIn()
    limits: BotLimitsIn = BotLimitsIn()
    sales: BotSalesIn = BotSalesIn()
    models: BotModelsIn | None = None
    messages: BotMessagesIn = BotMessagesIn()
    score_weights: Annotated[
        dict[Annotated[str, Field(max_length=40)], Annotated[int, Field(ge=0, le=100)]],
        Field(max_length=20),
    ] = Field(default_factory=dict)
    extra_injection_patterns: ShortList = Field(default_factory=list)


class BotConfigPatch(ApiModel):
    """Any config section; a section that is present replaces the stored one."""

    persona: Annotated[str, Field(max_length=4000)] | None = None
    purpose: Annotated[str, Field(max_length=4000)] | None = None
    instructions: Annotated[str, Field(max_length=8000)] | None = None
    restricted_topics: ShortList | None = None
    restricted_patterns: ShortList | None = None
    look: BotLookIn | None = None
    limits: BotLimitsIn | None = None
    sales: BotSalesIn | None = None
    models: BotModelsIn | None = None  # may be sent as null; see `model_fields_set`
    messages: BotMessagesIn | None = None
    score_weights: (
        Annotated[
            dict[Annotated[str, Field(max_length=40)], Annotated[int, Field(ge=0, le=100)]],
            Field(max_length=20),
        ]
        | None
    ) = None
    extra_injection_patterns: ShortList | None = None


class _OriginsMixin(ApiModel):
    @field_validator("allowed_origins", check_fields=False)
    @classmethod
    def _unique_lower(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else list(dict.fromkeys(o.lower() for o in v))


class BotCreate(_OriginsMixin):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    allowed_origins: Annotated[list[Origin], Field(max_length=50)] = Field(default_factory=list)
    config: BotConfigIn = BotConfigIn()


class BotPatch(_OriginsMixin):
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    enabled: bool | None = None
    allowed_origins: Annotated[list[Origin], Field(max_length=50)] | None = None
    config: BotConfigPatch | None = None


class BotOut(ApiModel):
    id: UUID
    public_id: str
    name: str
    enabled: bool
    allowed_origins: list[str]
    config: BotConfigIn


class EmbedOut(ApiModel):
    public_id: str
    loader_snippet: str
    iframe_snippet: str
    embed_url: str


class MediaOut(ApiModel):
    media_id: UUID
    url: str
