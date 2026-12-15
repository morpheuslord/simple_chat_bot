import base64
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from scb_core.settings import AppSettings, Environment, get_settings

GOOD_KEY = base64.b64encode(bytes(range(32))).decode()
TUNNEL_TOKEN = "eyJhIjoi" + "t" * 60
ABUSEIPDB_KEY = "0123456789abcdef" * 5

REQUIRED_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://scb:scb@db:5432/scb",
    "REDIS_URL": "redis://redis:6379/0",
    "APP_MASTER_KEY": GOOD_KEY,
    "CHAT_DOMAIN": "chat.example.com",
}

OPTIONAL_ENV = [
    "ENVIRONMENT",
    "TURNSTILE_SITE_KEY",
    "TURNSTILE_SECRET_KEY",
    "RETENTION_DAYS",
    "MEDIA_DIR",
    "ADMIN_BOOTSTRAP_EMAIL",
    "ADMIN_BOOTSTRAP_PASSWORD",
    "CF_ACCESS_TEAM_DOMAIN",
    "CF_ACCESS_AUD",
    "CONSOLE_DOMAIN",
    "CONSOLE_TUNNEL_TOKEN",
    "ABUSEIPDB_API_KEY",
    "DASHBOARD_BIND",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
]


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """A clean environment holding only the required variables."""
    for name in OPTIONAL_ENV:
        monkeypatch.delenv(name, raising=False)
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def build(**overrides: Any) -> AppSettings:
    values: dict[str, Any] = {
        "database_url": REQUIRED_ENV["DATABASE_URL"],
        "redis_url": REQUIRED_ENV["REDIS_URL"],
        "app_master_key": GOOD_KEY,
        "chat_domain": "chat.example.com",
    }
    values.update(overrides)
    return AppSettings(**values)


class TestDefaults:
    def test_loads_from_environment_with_spec_defaults(self, env: pytest.MonkeyPatch) -> None:
        settings = AppSettings()
        assert settings.environment is Environment.PRODUCTION
        assert settings.is_production
        assert settings.retention_days == 30
        assert settings.media_dir == Path("/data/media")
        assert settings.dashboard_bind == "127.0.0.1"
        assert settings.turnstile_site_key is None
        assert settings.turnstile_secret_key is None
        assert settings.admin_bootstrap_email is None
        assert settings.cf_access_team_domain is None
        assert settings.otel_exporter_otlp_endpoint is None

    def test_master_key_decodes_to_32_bytes(self, env: pytest.MonkeyPatch) -> None:
        assert AppSettings().master_key == bytes(range(32))

    def test_urlsafe_base64_master_key_is_accepted(self) -> None:
        raw = bytes([0xFB, 0xFF] * 16)
        settings = build(app_master_key=base64.urlsafe_b64encode(raw).decode())
        assert settings.master_key == raw

    def test_environment_names_are_case_insensitive(self, env: pytest.MonkeyPatch) -> None:
        env.setenv("ENVIRONMENT", "development")
        settings = AppSettings()
        assert settings.environment is Environment.DEVELOPMENT
        assert not settings.is_production

    def test_reads_optional_values(self, env: pytest.MonkeyPatch) -> None:
        env.setenv("TURNSTILE_SITE_KEY", "site")
        env.setenv("TURNSTILE_SECRET_KEY", "secret")
        env.setenv("RETENTION_DAYS", "7")
        env.setenv("MEDIA_DIR", "/srv/media")
        env.setenv("ADMIN_BOOTSTRAP_EMAIL", "owner@example.com")
        env.setenv("ADMIN_BOOTSTRAP_PASSWORD", "correct horse battery staple")
        settings = AppSettings()
        assert settings.turnstile_site_key == "site"
        assert settings.turnstile_secret_key is not None
        assert settings.turnstile_secret_key.get_secret_value() == "secret"
        assert settings.retention_days == 7
        assert settings.media_dir == Path("/srv/media")
        assert settings.admin_bootstrap_password is not None

    def test_settings_are_immutable(self) -> None:
        settings = build()
        with pytest.raises(ValidationError):
            settings.retention_days = 99  # type: ignore[misc]

    def test_get_settings_is_cached(self, env: pytest.MonkeyPatch) -> None:
        assert get_settings() is get_settings()


class TestSecretsStayHidden:
    def test_repr_and_dump_hide_secrets(self) -> None:
        settings = build(
            turnstile_secret_key="ts-secret",
            admin_bootstrap_email="a@b.co",
            admin_bootstrap_password="hunter2hunter2",
        )
        text = repr(settings) + str(settings.model_dump())
        assert GOOD_KEY not in text
        assert "ts-secret" not in text
        assert "hunter2hunter2" not in text

    def test_validation_error_does_not_echo_a_bad_key(self) -> None:
        bad = base64.b64encode(b"x" * 31).decode()
        with pytest.raises(ValidationError) as caught:
            build(app_master_key=bad)
        assert bad not in str(caught.value)


class TestMasterKeyValidation:
    @pytest.mark.parametrize(
        "value",
        [
            "",
            "   ",
            "not base64 at all!!",
            base64.b64encode(b"x" * 31).decode(),
            base64.b64encode(b"x" * 33).decode(),
            base64.b64encode(b"x" * 16).decode(),
            base64.b64encode(b"x" * 64).decode(),
            base64.b64encode(bytes(32)).decode()[:-2],
            "é" * 44,
            "A" * 10_000,
        ],
        ids=["empty", "blank", "garbage", "31", "33", "16", "64", "truncated", "unicode", "huge"],
    )
    def test_rejects_keys_that_are_not_32_bytes(self, value: str) -> None:
        with pytest.raises(ValidationError, match="APP_MASTER_KEY"):
            build(app_master_key=value)

    def test_master_key_is_required(self, env: pytest.MonkeyPatch) -> None:
        env.delenv("APP_MASTER_KEY")
        with pytest.raises(ValidationError):
            AppSettings()


class TestChatDomainValidation:
    @pytest.mark.parametrize(
        "value",
        ["chat.example.com", "CHAT.Example.COM", "a.b", "xn--bcher-kva.example", "localhost"],
    )
    def test_accepts_plain_hosts_and_lowercases(self, value: str) -> None:
        assert build(chat_domain=value).chat_domain == value.lower()

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "https://chat.example.com",
            "chat.example.com/",
            "chat.example.com/path",
            "chat.example.com:8443",
            "user@chat.example.com",
            "chat example.com",
            "*.example.com",
            "chat.example.com.",
            "-chat.example.com",
            "chat..example.com",
            "bücher.example",
            "chat.example.com?x=1",
            "chat.example.com#frag",
            "a" * 64 + ".com",
            ("a" * 60 + ".") * 5 + "com",
            "chat.example.com\n",
            "chat.example.com\x00",
            "\u212aiosk.example.com",
        ],
    )
    def test_rejects_anything_but_a_host(self, value: str) -> None:
        with pytest.raises(ValidationError, match="CHAT_DOMAIN"):
            build(chat_domain=value)


class TestOtherValidation:
    @pytest.mark.parametrize(
        "value",
        [
            "postgresql://scb:scb@db/scb",
            "sqlite+aiosqlite:///x.db",
            "mysql+asyncmy://x",
            "",
        ],
    )
    def test_database_url_must_use_asyncpg(self, value: str) -> None:
        with pytest.raises(ValidationError, match="DATABASE_URL"):
            build(database_url=value)

    @pytest.mark.parametrize("value", ["http://redis:6379", "", "memcached://x"])
    def test_redis_url_must_be_redis(self, value: str) -> None:
        with pytest.raises(ValidationError, match="REDIS_URL"):
            build(redis_url=value)

    @pytest.mark.parametrize("value", ["redis://r:6379/0", "rediss://r:6380/1", "unix:///r.sock"])
    def test_redis_url_accepts_supported_schemes(self, value: str) -> None:
        assert build(redis_url=value).redis_url == value

    @pytest.mark.parametrize("value", [0, -1, 100_000])
    def test_retention_days_must_be_sensible(self, value: int) -> None:
        with pytest.raises(ValidationError):
            build(retention_days=value)

    def test_unknown_environment_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            build(environment="staging")

    def test_bootstrap_email_and_password_go_together(self) -> None:
        with pytest.raises(ValidationError, match="ADMIN_BOOTSTRAP"):
            build(admin_bootstrap_email="owner@example.com")
        with pytest.raises(ValidationError, match="ADMIN_BOOTSTRAP"):
            build(admin_bootstrap_password="long enough password")

    def test_bootstrap_password_must_not_be_trivial(self) -> None:
        with pytest.raises(ValidationError, match="ADMIN_BOOTSTRAP_PASSWORD"):
            build(admin_bootstrap_email="owner@example.com", admin_bootstrap_password="short")

    def test_bootstrap_email_must_look_like_an_email(self) -> None:
        with pytest.raises(ValidationError, match="ADMIN_BOOTSTRAP_EMAIL"):
            build(admin_bootstrap_email="nobody", admin_bootstrap_password="long enough password")

    def test_cf_access_settings_go_together(self) -> None:
        with pytest.raises(ValidationError, match="CF_ACCESS"):
            build(cf_access_team_domain="team.cloudflareaccess.com")
        settings = build(cf_access_team_domain="team.cloudflareaccess.com", cf_access_aud="aud")
        assert settings.cf_access_enabled

    def test_console_settings_are_optional_and_independent(self, env: pytest.MonkeyPatch) -> None:
        settings = AppSettings()
        assert settings.console_domain is None and settings.console_tunnel_token is None
        env.setenv("CONSOLE_DOMAIN", "Console.Example.com.")
        assert AppSettings().console_domain == "console.example.com"
        assert AppSettings().console_tunnel_token is None
        env.delenv("CONSOLE_DOMAIN")
        env.setenv("CONSOLE_TUNNEL_TOKEN", TUNNEL_TOKEN)
        settings = AppSettings()
        assert settings.console_domain is None
        assert settings.console_tunnel_token is not None
        assert settings.console_tunnel_token.get_secret_value() == TUNNEL_TOKEN
        assert TUNNEL_TOKEN not in repr(settings) + str(settings.model_dump())

    def test_blank_console_settings_mean_unset(self, env: pytest.MonkeyPatch) -> None:
        env.setenv("CONSOLE_DOMAIN", " ")
        env.setenv("CONSOLE_TUNNEL_TOKEN", "")
        settings = AppSettings()
        assert settings.console_domain is None and settings.console_tunnel_token is None

    @pytest.mark.parametrize(
        "value",
        ["https://console.example.com", "console", "10.0.0.1", "a b.com", "console.example.com/x"],
    )
    def test_console_domain_must_be_a_full_host(self, value: str) -> None:
        with pytest.raises(ValidationError, match="CONSOLE_DOMAIN"):
            build(console_domain=value)

    def test_console_domain_must_not_be_the_chat_domain(self) -> None:
        with pytest.raises(ValidationError, match="CHAT_DOMAIN"):
            build(console_domain="CHAT.example.com")

    def test_bad_console_tunnel_token_is_rejected_without_echoing_it(self) -> None:
        with pytest.raises(ValidationError, match="CONSOLE_TUNNEL_TOKEN") as caught:
            build(console_tunnel_token="too short!")
        assert "too short!" not in str(caught.value)

    def test_abuseipdb_key_is_optional_and_hidden(self, env: pytest.MonkeyPatch) -> None:
        assert AppSettings().abuseipdb_api_key is None
        env.setenv("ABUSEIPDB_API_KEY", f"  {ABUSEIPDB_KEY}\n")
        settings = AppSettings()
        assert settings.abuseipdb_api_key is not None
        assert settings.abuseipdb_api_key.get_secret_value() == ABUSEIPDB_KEY
        assert ABUSEIPDB_KEY not in repr(settings) + str(settings.model_dump())

    @pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
    def test_blank_abuseipdb_key_means_unset(self, env: pytest.MonkeyPatch, blank: str) -> None:
        env.setenv("ABUSEIPDB_API_KEY", blank)
        assert AppSettings().abuseipdb_api_key is None

    @pytest.mark.parametrize(
        "bad", ["has a space", "x" * 201, "ключ", "nul\x00byte", "tab\tinside", "x" * 10_000]
    )
    def test_bad_abuseipdb_key_is_rejected_without_echoing_it(self, bad: str) -> None:
        with pytest.raises(ValidationError, match="ABUSEIPDB_API_KEY") as caught:
            build(abuseipdb_api_key=bad)
        assert bad not in str(caught.value)

    @pytest.mark.parametrize("good", ["k", "x" * 200, "!#$%&'()*+,-./:;<=>?@[]^_`{|}~"])
    def test_any_visible_ascii_abuseipdb_key_is_accepted(self, good: str) -> None:
        settings = build(abuseipdb_api_key=good)
        assert settings.abuseipdb_api_key is not None
        assert settings.abuseipdb_api_key.get_secret_value() == good

    def test_unknown_variables_are_ignored(self, env: pytest.MonkeyPatch) -> None:
        env.setenv("SOMETHING_ELSE", "1")
        assert AppSettings().chat_domain == "chat.example.com"
