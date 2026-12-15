"""AbuseIPDB lookups: who is behind an address in the request log or a ban."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator
from scb_core.settings import ABUSEIPDB_KEY

from .common import ApiModel

DEFAULT_MAX_AGE_DAYS = 90


class IpIntelSettings(ApiModel):
    """GET /ip-intel/settings. The key itself never leaves; `key_hint` shows its last characters.

    `source` is "env" while ABUSEIPDB_API_KEY is set (a key saved here is then
    kept but not used), "dashboard" for a saved key, and null without either.
    """

    configured: bool
    source: Literal["env", "dashboard"] | None
    key_hint: str | None
    max_age_days: int


class IpIntelSettingsUpdate(ApiModel):
    """PUT /ip-intel/settings. `api_key` is write-only: left out keeps the saved key,
    null or "" removes it, any other text replaces it. `max_age_days` left out keeps it."""

    api_key: Annotated[str, Field(max_length=4096)] | None = None
    max_age_days: Annotated[int, Field(ge=1, le=365)] | None = None

    @field_validator("api_key")
    @classmethod
    def _key_shape(cls, value: str | None) -> str | None:
        # The message never repeats the value: it is a secret.
        if value is None or value == "":
            return value
        # Only an exact "" removes the key; a value that is all spaces is a mistake.
        key = value.strip()
        if not ABUSEIPDB_KEY.fullmatch(key):
            raise ValueError(
                "must be the API key AbuseIPDB shows: up to 200 visible characters, no spaces"
            )
        return key

    @property
    def changes_key(self) -> bool:
        """True when this update stores or removes the saved key (not when it leaves it out)."""
        return "api_key" in self.model_fields_set

    @property
    def clears_key(self) -> bool:
        return self.changes_key and not self.api_key


class IpCategory(ApiModel):
    """One AbuseIPDB report category and how many recent reports named it."""

    id: int
    name: str
    count: int


class IpReputation(ApiModel):
    """GET /ip-intel/lookup: what AbuseIPDB knows about one public address.

    Reporters' comments are never kept or returned, only counts per category.
    `cached` says the answer came from this server's one-day cache.
    """

    ip: str
    abuse_confidence_score: Annotated[int, Field(ge=0, le=100)]
    total_reports: Annotated[int, Field(ge=0)]
    distinct_reporters: Annotated[int, Field(ge=0)]
    last_reported_at: datetime | None
    country_code: str | None
    usage_type: str | None
    isp: str | None
    domain: str | None
    hostnames: list[str]
    is_tor: bool
    is_whitelisted: bool | None
    categories: list[IpCategory]
    checked_at: datetime
    cached: bool
    report_url: str
