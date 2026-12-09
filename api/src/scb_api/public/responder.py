"""The seam between the gateway and the answer pipeline.

The real ``AnswerPipeline`` and the ``Responder`` protocol belong to
``scb_core.pipeline`` (workstream W6). Until that package exists this module
defines the same shapes locally; once it lands, these names should be
re-exported from there instead.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from scb_core.abuse.events import ScoringEvent
from scb_core.bots import BotView


class ReplyLabel(StrEnum):
    PLEASANTRY = "pleasantry"
    ANSWERED = "answered"
    NOT_IN_KNOWLEDGE = "not_in_knowledge"
    OFF_TOPIC = "off_topic"
    SENSITIVE = "sensitive"
    INJECTION = "injection"
    ABUSIVE = "abusive"
    UNAVAILABLE = "unavailable"


class ChatTurn(BaseModel):
    """One visitor message plus the context the pipeline needs."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    bot: BotView
    session_id: str | None
    message: str
    history: list[Any] = Field(default_factory=list)
    test_overrides: Any | None = None


class ChatReply(BaseModel):
    """What the pipeline decided to send back."""

    text: str
    label: ReplyLabel
    image_ids: list[UUID] = Field(default_factory=list)
    events: list[ScoringEvent] = Field(default_factory=list)
    usage: list[Any] = Field(default_factory=list)
    trace: Any | None = None


class Responder(Protocol):
    async def respond(self, turn: ChatTurn) -> ChatReply: ...


class PlaceholderResponder:
    """Stands in for the answer pipeline: always replies with the bot's unavailable message."""

    async def respond(self, turn: ChatTurn) -> ChatReply:
        return ChatReply(text=turn.bot.config.messages.unavailable, label=ReplyLabel.UNAVAILABLE)
