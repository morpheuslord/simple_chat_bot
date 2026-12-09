"""Turns a label into the text the visitor sees, plus scoring events."""

from __future__ import annotations

from typing import ClassVar
from uuid import UUID

from pydantic import BaseModel, Field

from scb_core.abuse.events import ScoringEvent
from scb_core.bots import BotView
from scb_core.pipeline.guard import GuardResult, GuardVerdict, PleasantryKind
from scb_core.pipeline.models import ReplyLabel


class RoutedReply(BaseModel):
    text: str
    label: ReplyLabel
    events: list[ScoringEvent] = Field(default_factory=list)
    image_ids: list[UUID] = Field(default_factory=list)


class ReplyRouter:
    """For every label except `answered`, the bot's configured message is sent
    and any model text is thrown away, so the reply can't drift.

    Events are only added when the visitor caused the outcome (the model or
    the guard judged their message). Outcomes caused by our own checks, such
    as an invalid model reply, carry no score.
    """

    _EVENTS: ClassVar[dict[ReplyLabel, ScoringEvent]] = {
        ReplyLabel.OFF_TOPIC: ScoringEvent.OFF_TOPIC,
        ReplyLabel.SENSITIVE: ScoringEvent.SENSITIVE,
        ReplyLabel.NOT_IN_KNOWLEDGE: ScoringEvent.NOT_IN_KNOWLEDGE,
        ReplyLabel.INJECTION: ScoringEvent.INJECTION,
        ReplyLabel.ABUSIVE: ScoringEvent.ABUSIVE,
    }

    def canned(
        self,
        label: ReplyLabel,
        bot: BotView,
        visitor_caused: bool = True,
        pleasantry: PleasantryKind | None = None,
    ) -> RoutedReply:
        if label is ReplyLabel.ANSWERED:
            raise ValueError("answered replies carry model text; use answered()")
        events = [self._EVENTS[label]] if visitor_caused and label in self._EVENTS else []
        return RoutedReply(text=self.text_for(label, bot, pleasantry), label=label, events=events)

    def answered(self, text: str, image_ids: list[UUID]) -> RoutedReply:
        return RoutedReply(text=text, label=ReplyLabel.ANSWERED, image_ids=image_ids)

    def for_guard(self, guard: GuardResult, bot: BotView) -> RoutedReply:
        """Canned reply for a message the input guard stopped."""
        match guard.verdict:
            case GuardVerdict.PLEASANTRY:
                return self.canned(ReplyLabel.PLEASANTRY, bot, pleasantry=guard.pleasantry)
            case GuardVerdict.INJECTION:
                return self.canned(ReplyLabel.INJECTION, bot)
            case GuardVerdict.TOO_LONG:
                # The widget enforces the limit, so a longer message was crafted.
                reply = self.canned(ReplyLabel.OFF_TOPIC, bot, visitor_caused=False)
                return reply.model_copy(update={"events": [ScoringEvent.PROTOCOL_VIOLATION]})
            case GuardVerdict.EMPTY:
                return self.canned(ReplyLabel.OFF_TOPIC, bot, visitor_caused=False)
        raise ValueError(f"guard verdict {guard.verdict} has no canned reply")

    def text_for(
        self, label: ReplyLabel, bot: BotView, pleasantry: PleasantryKind | None = None
    ) -> str:
        messages = bot.config.messages
        match label:
            case ReplyLabel.PLEASANTRY:
                kind = (pleasantry or PleasantryKind.GREETING).value
                return messages.pleasantry_replies.get(kind) or messages.greeting
            case ReplyLabel.NOT_IN_KNOWLEDGE:
                return self._with_next_step(messages.not_in_knowledge, bot)
            case ReplyLabel.SENSITIVE:
                return messages.deflection
            case ReplyLabel.UNAVAILABLE:
                return messages.unavailable
            case _:
                return messages.refusal

    @staticmethod
    def _with_next_step(text: str, bot: BotView) -> str:
        """Add the contact and call-to-action links unless the message has them."""
        sales = bot.config.sales
        parts = [text]
        if sales.contact and sales.contact not in text:
            parts.append(sales.contact)
        parts += [f"{c.label}: {c.url}" for c in sales.cta_links[:2] if c.url not in text]
        return "\n".join(p for p in parts if p)
