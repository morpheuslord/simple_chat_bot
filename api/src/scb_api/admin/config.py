"""Settings the admin app needs, kept apart from the shared AppSettings."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, IPvAnyNetwork, SecretStr
from scb_core.settings import ADMIN_SESSION_IDLE_TTL_S, DEFAULT_TRUSTED_PROXIES


class AdminConfig(BaseModel):
    """Everything the admin app reads from the environment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    environment: str = "production"
    csrf_key: bytes = Field(min_length=32, repr=False)
    media_dir: str = "/data/media"
    bootstrap_email: str | None = None
    bootstrap_password: SecretStr | None = None
    cf_access_team_domain: str | None = None
    cf_access_aud: str | None = None
    # Header the dashboard's nginx sets to the caller's address. It is read only
    # when the request comes straight from one of `trusted_proxies`.
    client_ip_header: str | None = "x-forwarded-for"
    trusted_proxies: tuple[IPvAnyNetwork, ...] = DEFAULT_TRUSTED_PROXIES

    # The public chat domain (CHAT_DOMAIN); the console domain must be another one.
    chat_domain: str = "chat.invalid"
    # CONSOLE_DOMAIN: when set it wins over the stored console domain.
    console_domain: str | None = None
    # Whether CONSOLE_TUNNEL_TOKEN is set (it then wins over the stored token). The
    # token itself is only read by the console-tunnel service, never by this app.
    console_tunnel_token_set: bool = False
    # ABUSEIPDB_API_KEY: when set it wins over the key saved from the dashboard.
    abuseipdb_api_key: SecretStr | None = Field(default=None, repr=False)
    # Key for hashing two-factor recovery codes (derived from the master key).
    # Left out (tests), it is derived from csrf_key instead.
    recovery_code_key: bytes | None = Field(default=None, min_length=32, repr=False)

    session_ttl_s: int = 12 * 3600
    # A session ends after this long without a request; 0 turns the idle timeout off.
    session_idle_ttl_s: int = ADMIN_SESSION_IDLE_TTL_S
    pending_ttl_s: int = 300
    login_window_s: int = 900
    login_max_failures_per_account: int = 5
    login_max_failures_per_ip: int = 20
    # Failures on one account from every address together, so spreading guesses
    # over many addresses does not multiply the budget.
    login_max_failures_per_account_any_ip: int = 20
    # Wrong current passwords when a signed-in user changes their password.
    password_change_max_failures: int = 5
    totp_max_attempts: int = 5  # wrong codes per pending login before it is dropped
    # Wrong codes per admin (across logins) before two-factor sign-in locks.
    totp_max_failures: int = 5
    totp_lock_s: int = 900  # first lock; each further lock doubles
    totp_lock_max_s: int = 24 * 3600
    totp_failure_memory_s: int = 2 * 24 * 3600  # how long failures and lock history count

    @property
    def docs_enabled(self) -> bool:
        return self.environment != "production"

    @property
    def cloudflare_access_enabled(self) -> bool:
        return bool(self.cf_access_team_domain and self.cf_access_aud)
