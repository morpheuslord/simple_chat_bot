"""Bans: durable in Postgres, mirrored in Redis for the hot path."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class BanKind(StrEnum):
    TEMPORARY = "temporary"
    MANUAL = "manual"
    PERMANENT = "permanent"


class BanScope(StrEnum):
    INSTALL = "install"
    BOT = "bot"


class ActiveBan(BaseModel):
    """A ban currently in force for some network."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    network: str
    kind: BanKind
    scope: BanScope
    bot_id: UUID | None = None
    ends_at: datetime | None = None

    def retry_after_s(self, now: datetime) -> int | None:
        """Seconds until the ban ends, or None for open-ended bans."""
        if self.ends_at is None:
            return None
        return max(1, int((self.ends_at - now).total_seconds()))
