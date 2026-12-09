"""The seam between the gateway and the answer pipeline.

The shapes (`ChatTurn`, `ChatReply`, `ReplyLabel`, `Responder`) live in
`scb_core.pipeline`; they are re-exported here for the gateway's modules.
"""

from __future__ import annotations

from scb_core.pipeline import ChatReply, ChatTurn, ReplyLabel, Responder

__all__ = ["ChatReply", "ChatTurn", "PlaceholderResponder", "ReplyLabel", "Responder"]


class PlaceholderResponder:
    """Used when the answer pipeline can't be built: always the unavailable message."""

    async def respond(self, turn: ChatTurn) -> ChatReply:
        return ChatReply(text=turn.bot.config.messages.unavailable, label=ReplyLabel.UNAVAILABLE)
