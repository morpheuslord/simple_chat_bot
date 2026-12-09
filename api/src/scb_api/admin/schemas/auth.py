"""Models for login, TOTP, sessions and admin accounts."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from .common import ApiModel

Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
NewPassword = Annotated[str, Field(min_length=12, max_length=256)]


class AdminOut(ApiModel):
    id: UUID
    email: str
    is_active: bool
    totp_enrolled: bool
    created_at: datetime


class LoginRequest(ApiModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=256)]


class LoginResponse(ApiModel):
    status: Literal["totp_required", "totp_setup_required"]
    csrf_token: str
    insecure_transport: bool


class TotpCodeRequest(ApiModel):
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class TotpSetupOut(ApiModel):
    secret: str
    otpauth_uri: str


class SessionOut(ApiModel):
    admin: AdminOut
    csrf_token: str
    insecure_transport: bool


class PasswordChange(ApiModel):
    current_password: Annotated[str, Field(min_length=1, max_length=256)]
    new_password: NewPassword


class AdminCreate(ApiModel):
    email: Email
    password: NewPassword


class AdminUpdate(ApiModel):
    is_active: bool | None = None
    password: NewPassword | None = None
