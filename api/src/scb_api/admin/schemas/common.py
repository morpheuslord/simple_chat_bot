"""Building blocks shared by every request and response model."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Query
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer
from scb_core.bots import ModelRef

__all__ = ["ModelRef"]


class ApiModel(BaseModel):
    """Base for all API models: unknown fields are an error."""

    model_config = ConfigDict(extra="forbid")


def _money_text(value: Decimal) -> str:
    return format(value, "f")


# Decimals travel as strings so no precision is lost in JSON.
MoneyOut = Annotated[Decimal, PlainSerializer(_money_text, return_type=str, when_used="json")]
MoneyIn = Annotated[
    Decimal,
    Field(ge=0, le=Decimal("1000000000"), max_digits=18, decimal_places=6),
    PlainSerializer(_money_text, return_type=str, when_used="json"),
]

ReplyLabel = Literal[
    "pleasantry",
    "answered",
    "not_in_knowledge",
    "off_topic",
    "sensitive",
    "injection",
    "abusive",
    "unavailable",
]
StageName = Literal["answer", "judge", "embed_query"]
ProviderKind = Literal[
    "openai",
    "anthropic",
    "google",
    "groq",
    "mistral",
    "openrouter",
    "bedrock",
    "ollama",
    "openai_compatible",
]
ItemState = Literal["approved", "held", "excluded"]
# Why a retrieved passage is there (scb_core.pipeline.models.PassageVia).
PassageVia = Literal["search", "section", "entity", "link"]

ShortText = Annotated[str, Field(min_length=1, max_length=200)]
Network = Annotated[str, Field(min_length=3, max_length=64)]


class Page[T](ApiModel):
    items: list[T]
    next_cursor: str | None = None


@dataclass(frozen=True)
class PageParams:
    """The `limit` and `cursor` query parameters of every list route."""

    limit: int = 50
    cursor: str | None = None


def page_params(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> PageParams:
    return PageParams(limit=limit, cursor=cursor)
