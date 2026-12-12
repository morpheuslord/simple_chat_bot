"""Models for login, TOTP, sessions and admin accounts."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from scb_core.db.enums import AccessLevel, AdminArea, AdminRole

from .common import ApiModel

Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
NewPassword = Annotated[str, Field(min_length=12, max_length=256)]
# Areas left out of a map mean `none`. Unknown areas or levels are a 422.
AccessMapIn = dict[AdminArea, AccessLevel]


class AdminOut(ApiModel):
    id: UUID
    email: str
    is_active: bool
    role: AdminRole
    permissions: dict[AdminArea, AccessLevel]  # effective access, every area listed
    totp_enrolled: bool
    totp_required: bool  # this user's own flag, as set on the Users page
    totp_enforced: bool  # must use two-factor: their own flag or the install-wide switch
    created_at: datetime


class LoginRequest(ApiModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=256)]


class LoginResponse(ApiModel):
    # totp_required: enter your code. totp_setup_required: enrol now, no way round it.
    # totp_setup_offered: enrol now, or skip it for this sign-in.
    status: Literal["totp_required", "totp_setup_required", "totp_setup_offered"]
    csrf_token: str
    insecure_transport: bool


class TotpCodeRequest(ApiModel):
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class LoginCodeRequest(ApiModel):
    """The sign-in code step: a 6-digit TOTP code or a recovery code like `k7m2-9xqp`."""

    code: Annotated[str, Field(pattern=r"^(?:[0-9]{6}|[A-Za-z0-9]{4}-?[A-Za-z0-9]{4})$")]


class RecoveryCodesOut(ApiModel):
    codes: list[str]  # shown once; only hashes are kept


class TotpSetupOut(ApiModel):
    secret: str
    otpauth_uri: str


class SessionOut(ApiModel):
    admin: AdminOut
    csrf_token: str
    insecure_transport: bool
    recovery_codes_left: int = 0  # unused two-factor recovery codes; 0 when none issued
    # Only right after two-factor is set up: the first recovery codes, shown this once.
    recovery_codes: list[str] | None = None


class AdminSessionOut(ApiModel):
    """One of the caller's own signed-in sessions."""

    id: UUID
    current: bool  # the session making this request
    device: str  # e.g. "Firefox on Linux", from the user agent
    ip: str | None
    user_agent: str | None
    route: Literal["console", "local"]
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime


class AdminSessionList(ApiModel):
    items: list[AdminSessionOut]
    idle_timeout_s: int
    absolute_timeout_s: int


class RevokedOut(ApiModel):
    revoked: int


class PasswordChange(ApiModel):
    current_password: Annotated[str, Field(min_length=1, max_length=256)]
    new_password: NewPassword


class AdminCreate(ApiModel):
    email: Email
    password: NewPassword
    role: AdminRole
    permissions: AccessMapIn | None = None
    totp_required: bool = False

    @model_validator(mode="after")
    def _map_only_for_custom(self) -> AdminCreate:
        if (self.role == AdminRole.CUSTOM) != (self.permissions is not None):
            raise ValueError("permissions are required for the custom role and only allowed there")
        return self


class AdminUpdate(ApiModel):
    is_active: bool | None = None
    password: NewPassword | None = None
    role: AdminRole | None = None
    permissions: AccessMapIn | None = None
    totp_required: bool | None = None

    @model_validator(mode="after")
    def _map_only_for_custom(self) -> AdminUpdate:
        if self.permissions is not None and self.role not in (None, AdminRole.CUSTOM):
            raise ValueError("permissions are only allowed with the custom role")
        return self
