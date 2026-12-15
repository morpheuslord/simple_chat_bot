"""Remote access: the console on its own domain, through its own Cloudflare Tunnel connector."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from .common import ApiModel

CheckState = Literal["ok", "warn", "fail", "unknown"]
ConnectorState = Literal["not_deployed", "stopped", "starting", "connected", "error"]

_TOKEN = re.compile(r"[A-Za-z0-9+/=_.-]{32,4096}", re.ASCII)
_AUD = re.compile(r"[A-Za-z0-9_-]{8,256}", re.ASCII)


def _blank_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value.strip() if isinstance(value, str) else value


class RemoteAccessIn(ApiModel):
    """PUT /system/remote-access. `tunnel_token` is write-only: null or absent keeps
    the stored one, "" removes it. Empty strings elsewhere mean "not set".
    `console_domain` and `tunnel_token` are ignored while CONSOLE_DOMAIN and
    CONSOLE_TUNNEL_TOKEN (respectively) are set in the environment."""

    enabled: bool
    console_domain: Annotated[str, Field(max_length=253)] | None = None
    tunnel_token: Annotated[str, Field(max_length=4096)] | None = None
    access_team_domain: Annotated[str, Field(max_length=253)] | None = None
    access_aud: Annotated[str, Field(max_length=256)] | None = None

    @field_validator("console_domain", "access_team_domain", "access_aud", mode="before")
    @classmethod
    def _blank(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("tunnel_token")
    @classmethod
    def _token_shape(cls, value: str | None) -> str | None:
        # The message never repeats the value: it is a secret.
        if value is None or value == "":
            return value
        token = value.strip()
        if not _TOKEN.fullmatch(token):
            raise ValueError("must be the tunnel token Cloudflare shows for the connector")
        return token

    @field_validator("access_aud")
    @classmethod
    def _aud_shape(cls, value: str | None) -> str | None:
        if value is not None and not _AUD.fullmatch(value):
            raise ValueError("must be the Application Audience (AUD) tag from Cloudflare Access")
        return value


class ConnectorOut(ApiModel):
    state: ConnectorState
    connections: int
    detail: str | None
    updated_at: datetime | None


class RemoteAccessCheck(ApiModel):
    id: Literal["connector", "domain", "access", "cookies"]
    state: CheckState
    title: str
    detail: str


class RemoteAccessOut(ApiModel):
    enabled: bool
    # On only because CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set and no
    # owner has turned it off; turning it off is saved and wins from then on.
    enabled_from_environment: bool
    console_domain: str | None
    console_domain_from_environment: bool
    chat_domain: str
    token_set: bool
    token_from_environment: bool
    access_team_domain: str | None
    access_aud: str | None
    access_from_environment: bool
    connector: ConnectorOut
    checks: list[RemoteAccessCheck]
    checked_at: datetime | None
