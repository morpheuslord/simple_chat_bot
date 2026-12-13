"""Providers (write-only credentials), prices, settings and overview."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator
from scb_core.abuse import EnforcementMode
from scb_core.bots import BotLimits

from .common import ApiModel, MoneyIn, MoneyOut, ProviderKind

# Credential keys each provider kind accepts; `required` must all be present.
ALLOWED_CREDENTIAL_KEYS: dict[str, set[str]] = {
    "openai": {"api_key"},
    "anthropic": {"api_key"},
    "google": {"api_key"},
    "groq": {"api_key"},
    "mistral": {"api_key"},
    "openrouter": {"api_key"},
    "ollama": {"api_key"},
    "openai_compatible": {"api_key"},
    "bedrock": {"access_key_id", "secret_access_key", "region", "session_token"},
}
REQUIRED_CREDENTIAL_KEYS: dict[str, set[str]] = {
    "openai": {"api_key"},
    "anthropic": {"api_key"},
    "google": {"api_key"},
    "groq": {"api_key"},
    "mistral": {"api_key"},
    "openrouter": {"api_key"},
    "ollama": set(),
    "openai_compatible": set(),
    "bedrock": {"access_key_id", "secret_access_key", "region"},
}
_ALL_KEYS = set().union(*ALLOWED_CREDENTIAL_KEYS.values())

Credentials = Annotated[
    dict[
        Annotated[str, Field(max_length=40)], Annotated[str, Field(min_length=1, max_length=4096)]
    ],
    Field(max_length=6),
]
BaseUrl = Annotated[str, Field(max_length=2048, pattern=r"^https?://[^\s]+$")]


class ProviderOut(ApiModel):
    """Never carries credential values, only which fields are set."""

    id: UUID
    name: str
    kind: ProviderKind
    base_url: str | None
    enabled: bool
    credentials_set: bool
    credential_fields_set: list[str]
    created_at: datetime
    updated_at: datetime


class ProviderCreate(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    kind: ProviderKind
    base_url: BaseUrl | None = None
    credentials: Credentials = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("credentials")
    @classmethod
    def _known_keys(cls, v: dict[str, str]) -> dict[str, str]:
        if set(v) - _ALL_KEYS:
            raise ValueError("unknown credential field")
        return v

    def check_kind_rules(self) -> None:
        """Raise ValueError when keys do not fit the provider kind."""
        if set(self.credentials) - ALLOWED_CREDENTIAL_KEYS[self.kind]:
            raise ValueError("credential field not valid for this provider")
        if REQUIRED_CREDENTIAL_KEYS[self.kind] - set(self.credentials):
            raise ValueError("a required credential field is missing")
        if self.kind in ("ollama", "openai_compatible") and not self.base_url:
            raise ValueError("base_url is required for this provider")


class ProviderPatch(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    base_url: BaseUrl | None = None
    enabled: bool | None = None
    credentials: Credentials | None = None

    @field_validator("credentials")
    @classmethod
    def _known_keys(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        if v is not None and set(v) - _ALL_KEYS:
            raise ValueError("unknown credential field")
        return v


class ProviderTestOut(ApiModel):
    ok: bool
    latency_ms: int
    detail: str | None


class PriceOut(ApiModel):
    id: UUID
    provider_kind: ProviderKind
    model_name: str
    input_per_mtok: MoneyOut
    output_per_mtok: MoneyOut
    cache_read_per_mtok: MoneyOut
    cache_write_per_mtok: MoneyOut
    source: Literal["default", "manual"]


class PriceUpsert(ApiModel):
    provider_kind: ProviderKind
    model_name: Annotated[str, Field(min_length=1, max_length=200)]
    input_per_mtok: MoneyIn
    output_per_mtok: MoneyIn
    cache_read_per_mtok: MoneyIn = Decimal(0)
    cache_write_per_mtok: MoneyIn = Decimal(0)


class ImportDefaultsOut(ApiModel):
    added: int
    updated: int
    kept_manual: int


class PriceCatalogOut(ApiModel):
    """The genai-prices catalog in use and how its last refresh went."""

    auto_update: bool
    origin: Literal["bundled", "remote"]
    bundled_version: str
    fetched_at: datetime | None
    models: int
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None


class ModelInUseOut(ApiModel):
    """A model a bot uses or recent traffic ran, and where its price comes from.

    `auto` is the catalog, `manual` a typed-in row, `missing` nobody knows it."""

    provider_kind: str
    model_name: str
    state: Literal["auto", "manual", "missing"]
    price_id: UUID | None
    input_per_mtok: MoneyOut | None
    output_per_mtok: MoneyOut | None
    bots: list[str]


class CatalogModelOut(ApiModel):
    provider_kind: ProviderKind
    model_name: str
    input_per_mtok: MoneyOut
    output_per_mtok: MoneyOut


class GatewayPolicy(ApiModel):
    score_half_life_minutes: Annotated[int, Field(ge=1, le=10080)] = 60
    warn_at: Annotated[int, Field(ge=1, le=1000)] = 10
    throttle_at: Annotated[int, Field(ge=1, le=1000)] = 20
    ban_at: Annotated[int, Field(ge=1, le=1000)] = 35
    throttle_seconds: Annotated[int, Field(ge=1, le=3600)] = 30
    ban_escalation_hours: Annotated[
        list[Annotated[int, Field(ge=1, le=24 * 365)]], Field(min_length=1, max_length=6)
    ] = Field(default_factory=lambda: [1, 24, 168])
    permanent_flag_after: Annotated[int, Field(ge=1, le=100)] = 3
    permanent_flag_window_days: Annotated[int, Field(ge=1, le=365)] = 30
    # Graded bans: soft signals (off topic, sensitive...) can throttle but never ban; a ban
    # needs hard evidence (tampering) or repeated medium signals (abuse, injection).
    enforcement: EnforcementMode = EnforcementMode.ENFORCE  # monitor: record, ban no one
    soft_score_cap: Annotated[int, Field(ge=1, le=1000)] = 30  # must be >= throttle_at
    hard_points_for_ban: Annotated[int, Field(ge=1, le=1000)] = 10
    medium_events_for_ban: Annotated[int, Field(ge=1, le=100)] = 4
    signal_window_s: Annotated[int, Field(ge=60, le=7 * 86400)] = 3600
    trusted_after_replies: Annotated[int, Field(ge=1, le=1000)] = 5
    trusted_point_factor: Annotated[float, Field(ge=0, le=1)] = 0.5


class SettingsDefaults(ApiModel):
    limits: BotLimits = BotLimits()


class EnvironmentInfo(ApiModel):
    """Read-only facts from the environment; secrets appear only as booleans."""

    chat_domain: str
    retention_days: int
    turnstile_site_key: str
    turnstile_secret_set: bool
    master_key_set: bool
    cloudflare_access_enabled: bool


class SettingsOut(ApiModel):
    gateway_policy: GatewayPolicy
    answer_mode: Literal["single_pass", "two_pass"]
    test_spend_cap_usd: MoneyOut
    defaults: SettingsDefaults
    require_totp: bool = False  # every dashboard user must set up two-factor
    auto_price_updates: bool = True  # the worker refreshes model prices daily
    environment: EnvironmentInfo


class SettingsPatch(ApiModel):
    gateway_policy: GatewayPolicy | None = None
    answer_mode: Literal["single_pass", "two_pass"] | None = None
    test_spend_cap_usd: MoneyIn | None = None
    defaults: SettingsDefaults | None = None
    require_totp: bool | None = None
    auto_price_updates: bool | None = None


class RotateOut(ApiModel):
    rotated_at: datetime


class OverviewBucket(ApiModel):
    bucket: str
    by_label: dict[str, int]
    verifications: int
    blocks: int


class OverviewTotals(ApiModel):
    messages: int
    answered: int
    deflected: int
    blocked: int
    verifications: int


class BotSpend(ApiModel):
    bot_id: UUID
    name: str
    today_usd: MoneyOut
    cap_usd: MoneyOut


class OverviewSpend(ApiModel):
    today_usd: MoneyOut
    per_bot: list[BotSpend]


class OverviewPending(ApiModel):
    held_items: int
    permanent_review: int
    failed_sources: int


class OverviewOut(ApiModel):
    range: str
    series: list[OverviewBucket]
    totals: OverviewTotals
    spend: OverviewSpend
    pending: OverviewPending
