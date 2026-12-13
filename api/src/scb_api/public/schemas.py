"""Strict request and response bodies of the public API (contract section 7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _StrictBody(BaseModel):
    """Exactly the listed fields, exact JSON types, nothing else."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ChallengeRequest(_StrictBody):
    ticket: str = Field(min_length=1, max_length=2048, pattern=r"^[A-Za-z0-9._~+/=-]+$")


class VerifyRequest(_StrictBody):
    challenge_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    turnstile_token: str = Field(min_length=1, max_length=2048, pattern=r"^[\x21-\x7e]+$")


class ChatRequest(_StrictBody):
    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def _storable(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("message contains a NUL character")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("message is not valid unicode") from exc
        if not value.strip():
            raise ValueError("message is blank")
        return value


class ChallengeResponse(BaseModel):
    challenge_id: str
    nonce: str
    action: Literal["chat"] = "chat"


class VerifyResponse(BaseModel):
    session_key: str
    expires_in: int
    messages_left: int


class ReplyImage(BaseModel):
    url: str
    caption: str | None = None


class ChatResponse(BaseModel):
    reply: str
    label: str
    images: list[ReplyImage] = Field(default_factory=list)
    messages_left: int
    notice: Literal["warning"] | None = None


class ErrorBody(BaseModel):
    """The JSON error envelope. A ban refusal also carries ``retry_after_s``
    (null for an open-ended ban) and ``reference``, the ban's short code the
    visitor can quote to the site owner. Other errors send only the first two
    fields (dump with ``exclude_unset``)."""

    error: str
    request_id: str
    retry_after_s: int | None = None
    reference: str | None = None
