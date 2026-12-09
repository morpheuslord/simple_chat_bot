"""The coarse error codes the public API returns, and the rejection carrying them."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from scb_core.abuse.events import ScoringEvent
    from scb_core.bots import BotView


class ErrorCode(StrEnum):
    """Public error codes. Callers never learn which check failed beyond these."""

    REVERIFY = "reverify"
    SLOW_DOWN = "slow_down"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"
    BAD_REQUEST = "bad_request"

    @property
    def status(self) -> int:
        return {
            ErrorCode.REVERIFY: 401,
            ErrorCode.SLOW_DOWN: 429,
            ErrorCode.BLOCKED: 403,
            ErrorCode.UNAVAILABLE: 503,
            ErrorCode.BAD_REQUEST: 400,
        }[self]


class GatewayRejection(Exception):
    """A request the gateway refuses.

    ``reason`` is a short internal label for the request log, never sent to
    the caller. ``event`` is what gets scored, if anything.
    """

    def __init__(
        self,
        code: ErrorCode,
        reason: str,
        event: ScoringEvent | None = None,
        *,
        bot: BotView | None = None,
        retry_after_s: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.event = event
        self.bot = bot
        self.retry_after_s = retry_after_s
        self.details = details or {}
