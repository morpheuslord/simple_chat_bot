"""Per-session conversation history in Redis, as Pydantic AI messages."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import timedelta
from typing import Any, Protocol

from pydantic import ValidationError
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
    sanitize_messages,
)

logger = logging.getLogger(__name__)


class KeyedRedis(Protocol):
    """The slice of `scb_core.redis_store.RedisStore` this class uses."""

    @property
    def client(self) -> Any: ...

    def key(self, *parts: str) -> str: ...


class HistoryStore:
    """Keeps the last K turns of a session at `session:{sid}:hist`.

    Only plain turns are kept: the visitor's text and the reply that was
    actually sent (canned or answered). Anything else found in stored history
    (tool calls, system prompts, instructions) is dropped on load, and the
    result is passed through Pydantic AI's `sanitize_messages`.
    """

    MAX_STORED_BYTES = 64_000

    def __init__(self, redis: KeyedRedis, ttl: timedelta = timedelta(minutes=30)) -> None:
        self._redis = redis
        self._ttl = ttl

    async def load(self, session_id: str, turns: int) -> list[ModelMessage]:
        raw = await self._redis.client.get(self._key(session_id))
        if not raw:
            return []
        try:
            messages = ModelMessagesTypeAdapter.validate_json(raw)
        except ValidationError:
            logger.warning("dropping unreadable chat history")
            await self.clear(session_id)
            return []
        return self.trim(messages, turns)

    async def append(self, session_id: str, visitor_text: str, reply_text: str, turns: int) -> None:
        history = await self.load(session_id, turns)
        history += [
            ModelRequest(parts=[UserPromptPart(visitor_text)]),
            ModelResponse(parts=[TextPart(reply_text)]),
        ]
        history = self.trim(history, turns)
        payload = ModelMessagesTypeAdapter.dump_json(history)
        while len(payload) > self.MAX_STORED_BYTES and history:
            history = history[2:]
            payload = ModelMessagesTypeAdapter.dump_json(history)
        await self._redis.client.set(
            self._key(session_id), payload, ex=int(self._ttl.total_seconds())
        )

    async def clear(self, session_id: str) -> None:
        await self._redis.client.delete(self._key(session_id))

    @staticmethod
    def trim(messages: Sequence[ModelMessage], turns: int) -> list[ModelMessage]:
        """Sanitise, keep plain text turns only, then the last `turns` pairs."""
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
        kept = pairs[-turns:] if turns > 0 else []
        return [m for pair in kept for m in pair]

    @staticmethod
    def transcript(messages: Sequence[ModelMessage], turns: int) -> list[tuple[str, str]]:
        """History as ("visitor"|"assistant", text) pairs for the answer prompt."""
        lines: list[tuple[str, str]] = []
        for message in HistoryStore.trim(messages, turns):
            if isinstance(message, ModelRequest):
                part = message.parts[0]
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    lines.append(("visitor", part.content))
            else:
                lines.append(
                    (
                        "assistant",
                        "".join(p.content for p in message.parts if isinstance(p, TextPart)),
                    )
                )
        return lines

    def _key(self, session_id: str) -> str:
        return self._redis.key("session", session_id, "hist")
