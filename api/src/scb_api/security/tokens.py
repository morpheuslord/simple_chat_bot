"""Claims carried inside the gateway's signed tokens."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class _Claims(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmbedTicketClaims(_Claims):
    """Ties a challenge to one embed load: bot, parent page origin and IP."""

    bot_id: str = Field(max_length=64)
    parent_origin: str = Field(max_length=300)
    ip_hash: str = Field(max_length=64)
    issued_at: int


class SessionKeyClaims(_Claims):
    """Identifies a live chat session; expiry and key id live in the token itself."""

    sid: str = Field(max_length=64)
    bot_id: str = Field(max_length=64)
    ip_hash: str = Field(max_length=64)
    ua_hash: str = Field(max_length=64)


class MediaClaims(_Claims):
    """Grants one session access to one knowledge image until the session ends."""

    image_id: UUID
    bot_id: str = Field(max_length=64)
    sid: str = Field(max_length=64)
