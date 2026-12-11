"""Bot models. The configuration itself is the core `BotConfig`; only the envelope is new."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, Field, StrictBool, field_validator
from scb_core.bots import (
    BotCache,
    BotConfig,
    BotLimits,
    BotLook,
    BotMessages,
    BotModels,
    BotSales,
)

from .common import ApiModel

_DOMAIN = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+(:[0-9]{1,5})?"
_ORIGIN = rf"^(https://(\*\.)?{_DOMAIN}|http://localhost(:[0-9]{{1,5}})?)$"
Origin = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
    Field(max_length=255, pattern=_ORIGIN),
]
Name = Annotated[str, Field(min_length=1, max_length=120)]
ShortList = Annotated[list[Annotated[str, Field(max_length=500)]], Field(max_length=100)]
Scores = Annotated[dict[str, Annotated[int, Field(ge=0, le=1000)]], Field(max_length=50)]


class BotConfigPatch(ApiModel):
    """Any config section; a section that is present replaces the stored one."""

    persona: Annotated[str, Field(max_length=2000)] | None = None
    purpose: Annotated[str, Field(max_length=4000)] | None = None
    instructions: Annotated[str, Field(max_length=8000)] | None = None
    diagrams: StrictBool | None = None
    restricted_topics: ShortList | None = None
    restricted_patterns: ShortList | None = None
    look: BotLook | None = None
    limits: BotLimits | None = None
    sales: BotSales | None = None
    models: BotModels | None = None  # may be sent as null; see `model_fields_set`
    messages: BotMessages | None = None
    score_weights: Scores | None = None
    extra_injection_patterns: ShortList | None = None
    cache: BotCache | None = None


class _OriginsMixin(ApiModel):
    @field_validator("allowed_origins", check_fields=False)
    @classmethod
    def _unique(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else list(dict.fromkeys(v))


class BotCreate(_OriginsMixin):
    name: Name
    allowed_origins: Annotated[list[Origin], Field(max_length=50)] = Field(default_factory=list)
    config: BotConfig = Field(default_factory=BotConfig)


class BotPatch(_OriginsMixin):
    name: Name | None = None
    enabled: bool | None = None
    allowed_origins: Annotated[list[Origin], Field(max_length=50)] | None = None
    config: BotConfigPatch | None = None


class BotOut(ApiModel):
    id: UUID
    public_id: str
    name: str
    enabled: bool
    allowed_origins: list[str]
    config: BotConfig


class EmbedOut(ApiModel):
    public_id: str
    loader_snippet: str
    iframe_snippet: str
    embed_url: str


class MediaOut(ApiModel):
    media_id: UUID
    url: str
