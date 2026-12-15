"""Install-wide configuration, read only from environment variables.

Secrets live in the environment and nowhere else. They are held as SecretStr
so they never show up in reprs, dumps, logs, or validation errors.
"""

import base64
import binascii
import re
from enum import StrEnum
from functools import cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, ClassVar, Self

from pydantic import Field, IPvAnyNetwork, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# Who may tell the admin API the caller's address (X-Forwarded-For). The admin
# API is only reachable from the dashboard container, so private and loopback
# networks cover the docker bridge without trusting anything on the internet.
DEFAULT_TRUSTED_PROXIES: tuple[IPv4Network | IPv6Network, ...] = tuple(
    ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "fc00::/7",
    )
)

# A dashboard session ends after this long without a request (its absolute
# lifetime is separate). The worker's purge uses the same figure.
ADMIN_SESSION_IDLE_TTL_S = 30 * 60

# The shape of a Cloudflare Tunnel token (CONSOLE_TUNNEL_TOKEN).
_TUNNEL_TOKEN = re.compile(r"[A-Za-z0-9+/=_.-]{32,4096}", re.ASCII)

# The shape of an AbuseIPDB API key (ABUSEIPDB_API_KEY, or one saved from the
# dashboard): visible ASCII only, since it travels in an HTTP header.
ABUSEIPDB_KEY = re.compile(r"[\x21-\x7e]{1,200}", re.ASCII)


class Environment(StrEnum):
    PRODUCTION = "production"
    DEVELOPMENT = "development"
    TEST = "test"


class HostName:
    """Rules for a bare DNS host name such as ``chat.example.com``.

    Only ASCII is accepted, so internationalised names must be given in their
    punycode form (``xn--...``). This keeps look-alike characters out.
    """

    _LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
    MAX_LENGTH = 253

    @classmethod
    def is_valid(cls, value: str) -> bool:
        if not value or len(value) > cls.MAX_LENGTH or not value.isascii():
            return False
        return all(cls._LABEL.fullmatch(label) for label in value.split("."))

    @classmethod
    def normalise(cls, value: str) -> str:
        """Lower-case a host name, or raise ValueError if it is not one."""
        # Check before lower-casing: some unicode letters lower-case to ASCII.
        if not value.isascii():
            raise ValueError("must be a plain ASCII host name")
        host = value.lower()
        if not cls.is_valid(host):
            raise ValueError("must be a plain host name, e.g. chat.example.com")
        return host


class AppSettings(BaseSettings):
    """All settings from the environment. Variable names match field names in upper case."""

    model_config = SettingsConfigDict(
        frozen=True,
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    MASTER_KEY_BYTES: ClassVar[int] = 32
    MIN_BOOTSTRAP_PASSWORD: ClassVar[int] = 12

    environment: Environment = Environment.PRODUCTION
    database_url: str
    redis_url: str
    app_master_key: SecretStr
    chat_domain: str
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None
    retention_days: int = Field(default=30, ge=1, le=3650)
    media_dir: Path = Path("/data/media")
    admin_bootstrap_email: str | None = None
    admin_bootstrap_password: SecretStr | None = None
    cf_access_team_domain: str | None = None
    cf_access_aud: str | None = None
    dashboard_bind: str = "127.0.0.1"
    # Comma-separated networks, e.g. "172.18.0.0/16"; an empty value trusts no proxy.
    admin_trusted_proxies: Annotated[tuple[IPvAnyNetwork, ...], NoDecode] = DEFAULT_TRUSTED_PROXIES
    # Who may tell the public API the visitor's address (CF-Connecting-IP, else
    # X-Forwarded-For): the cloudflared connector, which reaches api-public over
    # the compose network. The default covers loopback and the private ranges
    # Docker hands out. Env PUBLIC_TRUSTED_PROXIES, same format as above.
    public_trusted_proxies: Annotated[tuple[IPvAnyNetwork, ...], NoDecode] = DEFAULT_TRUSTED_PROXIES
    otel_exporter_otlp_endpoint: str | None = None
    # Remote access: the console's host name and its Cloudflare Tunnel token. Each,
    # when set, wins over the value saved from the dashboard (which then cannot
    # change it). Turning remote access on and off stays in the dashboard.
    console_domain: str | None = None
    console_tunnel_token: SecretStr | None = None
    # The console-tunnel service re-reads its settings this often (seconds) and
    # runs this cloudflared binary.
    console_tunnel_poll_s: float = Field(default=10.0, ge=1, le=300)
    cloudflared_path: str = "cloudflared"
    # AbuseIPDB key for the dashboard's IP lookups. When set it wins over a key
    # saved from the dashboard. Lookups only: nothing is ever reported to AbuseIPDB.
    abuseipdb_api_key: SecretStr | None = None

    @field_validator("environment", mode="before")
    @classmethod
    def _environment_lowercase(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @field_validator("admin_trusted_proxies", "public_trusted_proxies", mode="before")
    @classmethod
    def _trusted_proxies_from_text(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(part.strip() for part in value.split(",") if part.strip())
        return value

    @field_validator("database_url")
    @classmethod
    def _database_url_is_asyncpg(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must start with postgresql+asyncpg://")
        return value

    @field_validator("redis_url")
    @classmethod
    def _redis_url_is_redis(cls, value: str) -> str:
        if not value.startswith(("redis://", "rediss://", "unix://")):
            raise ValueError("REDIS_URL must start with redis://, rediss:// or unix://")
        return value

    @field_validator("app_master_key")
    @classmethod
    def _master_key_is_32_bytes(cls, value: SecretStr) -> SecretStr:
        cls._decode_master_key(value)
        return value

    @field_validator("chat_domain")
    @classmethod
    def _chat_domain_is_a_host(cls, value: str) -> str:
        try:
            return HostName.normalise(value)
        except ValueError:
            raise ValueError(
                "CHAT_DOMAIN must be a host name only, e.g. chat.example.com"
            ) from None

    @field_validator("console_domain", "console_tunnel_token", "abuseipdb_api_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("console_domain")
    @classmethod
    def _console_domain_is_a_host(cls, value: str | None) -> str | None:
        if value is None:
            return None
        message = "CONSOLE_DOMAIN must be a full host name only, e.g. console.example.com"
        try:
            host = HostName.normalise(value.removesuffix("."))
        except ValueError:
            raise ValueError(message) from None
        labels = host.split(".")
        if len(labels) < 2 or labels[-1].isdigit():
            raise ValueError(message)
        return host

    @field_validator("console_tunnel_token")
    @classmethod
    def _console_tunnel_token_shape(cls, value: SecretStr | None) -> SecretStr | None:
        # The message never repeats the value: it is a secret.
        if value is not None and not _TUNNEL_TOKEN.fullmatch(value.get_secret_value()):
            raise ValueError(
                "CONSOLE_TUNNEL_TOKEN must be the tunnel token Cloudflare shows for the connector"
            )
        return value

    @field_validator("abuseipdb_api_key")
    @classmethod
    def _abuseipdb_key_shape(cls, value: SecretStr | None) -> SecretStr | None:
        # The message never repeats the value: it is a secret.
        if value is not None and not ABUSEIPDB_KEY.fullmatch(value.get_secret_value()):
            raise ValueError(
                "ABUSEIPDB_API_KEY must be the API key AbuseIPDB shows (up to 200 visible "
                "characters, no spaces)"
            )
        return value

    @model_validator(mode="after")
    def _paired_values(self) -> Self:
        email, password = self.admin_bootstrap_email, self.admin_bootstrap_password
        if (email is None) != (password is None):
            raise ValueError("ADMIN_BOOTSTRAP_EMAIL and ADMIN_BOOTSTRAP_PASSWORD go together")
        if email is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("ADMIN_BOOTSTRAP_EMAIL must be an email address")
        if password is not None and len(password.get_secret_value()) < self.MIN_BOOTSTRAP_PASSWORD:
            raise ValueError("ADMIN_BOOTSTRAP_PASSWORD is too short")
        if (self.cf_access_team_domain is None) != (self.cf_access_aud is None):
            raise ValueError("CF_ACCESS_TEAM_DOMAIN and CF_ACCESS_AUD go together")
        if self.console_domain is not None and self.console_domain == self.chat_domain:
            raise ValueError("CONSOLE_DOMAIN must not be the same as CHAT_DOMAIN")
        return self

    @property
    def master_key(self) -> bytes:
        """The decoded 32-byte master key. Never log or return this anywhere."""
        return self._decode_master_key(self.app_master_key)

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def cf_access_enabled(self) -> bool:
        return self.cf_access_team_domain is not None and self.cf_access_aud is not None

    @classmethod
    def _decode_master_key(cls, value: SecretStr) -> bytes:
        text = value.get_secret_value().strip()
        try:
            raw = base64.b64decode(text.replace("-", "+").replace("_", "/"), validate=True)
        except (binascii.Error, ValueError):
            raw = b""
        if len(raw) != cls.MASTER_KEY_BYTES:
            raise ValueError("APP_MASTER_KEY must be base64 of exactly 32 random bytes")
        return raw


@cache
def get_settings() -> AppSettings:
    """Load settings once per process."""
    return AppSettings()
