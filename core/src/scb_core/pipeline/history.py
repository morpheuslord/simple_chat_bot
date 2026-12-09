"""Conversation history as Pydantic AI messages.

The gateway's session service stores the turns per session in Redis, next
to the session itself, so they expire and end with it. This class turns
those plain (visitor, reply) pairs into Pydantic AI messages for `ChatTurn`,
and cleans any history it is given before the answer call sees it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
    sanitize_messages,
)


class ConversationHistory:
    """Builds, sanitises and trims chat history.

    Only plain turns survive: the visitor's text and the reply that was
    actually sent (canned or answered). System prompts, instructions and
    tool calls found in a history are dropped, and what is left also goes
    through Pydantic AI's `sanitize_messages`.
    """

    @staticmethod
    def from_turns(turns: Iterable[tuple[str, str]]) -> list[ModelMessage]:
        """(visitor text, reply text) pairs, oldest first, as messages."""
        messages: list[ModelMessage] = []
        for visitor, reply in turns:
            messages.append(ModelRequest(parts=[UserPromptPart(visitor)]))
            messages.append(ModelResponse(parts=[TextPart(reply)]))
        return messages

    @staticmethod
    def trim(messages: Sequence[ModelMessage], turns: int) -> list[ModelMessage]:
        """Sanitise, keep plain text turns only, then the last `turns` pairs."""
        if turns <= 0 or not messages:
            return []
        pairs: list[tuple[ModelMessage, ModelMessage]] = []
        pending: ModelRequest | None = None
        for message in sanitize_messages(list(messages)):
            if isinstance(message, ModelRequest):
                texts = [p for p in message.parts if isinstance(p, UserPromptPart)]
                if texts and isinstance(texts[-1].content, str):
                    pending = ModelRequest(parts=[UserPromptPart(texts[-1].content)])
            elif isinstance(message, ModelResponse) and pending is not None:
                text = "".join(p.content for p in message.parts if isinstance(p, TextPart))
                pairs.append((pending, ModelResponse(parts=[TextPart(text)])))
                pending = None
        return [m for pair in pairs[-turns:] for m in pair]

    @classmethod
    def transcript(cls, messages: Sequence[ModelMessage], turns: int) -> list[tuple[str, str]]:
        """History as ("visitor"|"assistant", text) lines for the answer prompt."""
        lines: list[tuple[str, str]] = []
        for message in cls.trim(messages, turns):
            if isinstance(message, ModelRequest):
                part = message.parts[0]
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    lines.append(("visitor", part.content))
            else:
                text = "".join(p.content for p in message.parts if isinstance(p, TextPart))
                lines.append(("assistant", text))
        return lines
