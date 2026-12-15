"""Remote access: the endpoints, the console route rules and the console-tunnel supervisor."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from scb_api.admin import AdminAppFactory, AdminConfig
from scb_api.admin.ports import ConnectorStatus, DomainProbeResult, RemoteAccessRecord
from scb_api.admin.security.remote import RemoteAccessSettings, RemoteAccessView
from scb_api.admin.services.remote_access import (
    TOKEN_CONTEXT,
    CloudflaredLauncher,
    ConsoleTunnelSupervisor,
    HttpDomainProbe,
    MemoryRemoteAccessStore,
    SqlRemoteAccessStore,
)
from scb_core.db.enums import AdminRole

from .conftest import Harness
from .fakes import FakeClock, FakeSealer
from .test_cloudflare import AUD, TEAM, StaticJwks, make_token

TOKEN = "eyJhIjoi" + "x" * 60
CONSOLE = "console.example.com"
CONSOLE_HEADERS = {"X-SCB-Route": "console", "X-Forwarded-Proto": "https"}


class FakeStatus:
    def __init__(self, status: ConnectorStatus | None = None) -> None:
        self.status = status
        self.ttl: int | None = None
        self.cleared = False

    async def read(self) -> ConnectorStatus | None:
        return self.status

    async def write(self, status: ConnectorStatus, ttl_s: int) -> None:
        self.status, self.ttl = status, ttl_s

    async def clear(self) -> None:
        self.status, self.cleared = None, True


class FakeProbe:
    def __init__(self, result: DomainProbeResult) -> None:
        self.result = result
        self.domains: list[str] = []

    async def probe(self, domain: str) -> DomainProbeResult:
        self.domains.append(domain)
        return self.result


def build(h: Harness, store: MemoryRemoteAccessStore, **services: Any) -> None:
    h.services.remote_access = store
    for name, value in services.items():
        setattr(h.services, name, value)
    h.app = AdminAppFactory(h.config, h.services).build()


@pytest.fixture
async def remote() -> AsyncIterator[tuple[Harness, MemoryRemoteAccessStore]]:
    h = Harness()
    store = MemoryRemoteAccessStore()
    build(
        h,
        store,
        connector_status=FakeStatus(ConnectorStatus("connected", 4, None, None)),
        domain_probe=FakeProbe(DomainProbeResult(status=200, body="ok\n")),
    )
    await h.open()
    await h.add_admin()
    await h.sign_in()
    yield h, store
    await h.close()


def body(**kw: Any) -> dict[str, Any]:
    return {"enabled": True, "console_domain": CONSOLE, "tunnel_token": TOKEN, **kw}


class TestEndpoints:
    async def test_save_seals_the_token_and_never_echoes_it(self, remote: Any) -> None:
        h, store = remote
        r = await h.put("/system/remote-access", json=body())
        assert r.status_code == 200, r.text
        assert TOKEN not in r.text
        out = r.json()
        assert out["token_set"] is True and out["enabled"] is True
        assert out["connector"]["state"] == "connected"
        assert store.record.tunnel_token_sealed is not None
        assert FakeSealer().open(store.record.tunnel_token_sealed, TOKEN_CONTEXT) == TOKEN.encode()
        assert h.audit.events and TOKEN not in str(h.audit.events)

    async def test_null_keeps_and_empty_clears_the_token(self, remote: Any) -> None:
        h, store = remote
        await h.put("/system/remote-access", json=body())
        r = await h.put("/system/remote-access", json=body(enabled=False, tunnel_token=None))
        assert r.json()["token_set"] is True
        r = await h.put("/system/remote-access", json=body(enabled=False, tunnel_token=""))
        assert r.json()["token_set"] is False and store.record.tunnel_token_sealed is None

    @pytest.mark.parametrize(
        "domain", ["http://console.example.com", "console", "10.0.0.1", "a b.com", "chat.invalid"]
    )
    async def test_console_domain_must_be_a_bare_host(self, remote: Any, domain: str) -> None:
        h, _ = remote
        r = await h.put("/system/remote-access", json=body(console_domain=domain))
        assert r.status_code == 422, r.text

    async def test_only_an_owner_changes_it(self, remote: Any) -> None:
        h, _ = remote
        await h.add_admin(
            "viewer@example.com",
            role=AdminRole.CUSTOM,
            permissions={"settings": "edit"},
            totp=True,
        )
        await h.sign_in("viewer@example.com")
        assert (await h.get("/system/remote-access")).status_code == 200
        assert (await h.put("/system/remote-access", json=body())).status_code == 403

    async def test_check_runs_the_probe(self, remote: Any) -> None:
        h, _ = remote
        await h.put("/system/remote-access", json=body())
        r = await h.post("/system/remote-access/check")
        checks = {c["id"]: c["state"] for c in r.json()["checks"]}
        assert checks == {"connector": "ok", "domain": "ok", "access": "warn", "cookies": "ok"}
        assert r.json()["checked_at"] is not None

    async def test_environment_access_wins(self) -> None:
        h = Harness(cf_access_team_domain=TEAM, cf_access_aud=AUD)
        store = MemoryRemoteAccessStore(
            RemoteAccessRecord(access_team_domain="other", access_aud="stored-aud-1")
        )
        build(h, store, jwks=StaticJwks())
        await h.open()
        try:
            await h.add_admin()
            h.client.headers["Cf-Access-Jwt-Assertion"] = make_token()  # type: ignore[union-attr]
            await h.sign_in()
            out = (await h.get("/system/remote-access")).json()
            assert out["access_from_environment"] is True
            assert (out["access_team_domain"], out["access_aud"]) == (TEAM, AUD)
        finally:
            await h.close()


class TestEnvironmentConsoleSettings:
    """CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN win over the stored values and lock them."""

    ENV_DOMAIN = "admin.example.org"

    async def open(
        self, store: MemoryRemoteAccessStore, **config: Any
    ) -> tuple[Harness, FakeProbe]:
        h = Harness(**config)
        probe = FakeProbe(DomainProbeResult(status=200, body="ok\n"))
        build(h, store, connector_status=FakeStatus(), domain_probe=probe)
        await h.open()
        await h.add_admin()
        await h.sign_in()
        return h, probe

    async def test_environment_domain_wins_and_is_flagged(self) -> None:
        store = MemoryRemoteAccessStore(RemoteAccessRecord(console_domain=CONSOLE))
        h, probe = await self.open(store, console_domain=self.ENV_DOMAIN)
        try:
            out = (await h.get("/system/remote-access")).json()
            assert out["console_domain"] == self.ENV_DOMAIN
            assert out["console_domain_from_environment"] is True
            assert out["token_from_environment"] is False and out["token_set"] is False
            await h.post("/system/remote-access/check")
            assert probe.domains == [self.ENV_DOMAIN]
        finally:
            await h.close()

    async def test_stored_values_show_without_the_environment(self, remote: Any) -> None:
        h, _ = remote
        out = (await h.put("/system/remote-access", json=body())).json()
        assert out["console_domain"] == CONSOLE and out["token_set"] is True
        assert out["console_domain_from_environment"] is False
        assert out["token_from_environment"] is False

    async def test_environment_token_counts_as_set(self) -> None:
        h, _ = await self.open(MemoryRemoteAccessStore(), console_tunnel_token_set=True)
        try:
            out = (await h.get("/system/remote-access")).json()
            assert out["token_set"] is True and out["token_from_environment"] is True
            assert out["console_domain_from_environment"] is False
        finally:
            await h.close()

    async def test_body_values_for_locked_fields_are_ignored(self) -> None:
        sealed = FakeSealer().seal(b"stored-token", TOKEN_CONTEXT)
        store = MemoryRemoteAccessStore(
            RemoteAccessRecord(console_domain=CONSOLE, tunnel_token_sealed=sealed)
        )
        h, _ = await self.open(store, console_domain=self.ENV_DOMAIN, console_tunnel_token_set=True)
        try:
            r = await h.put(
                "/system/remote-access",
                json=body(console_domain="other.example.net", tunnel_token=TOKEN),
            )
            assert r.status_code == 200, r.text
            assert store.record.console_domain == CONSOLE
            assert store.record.tunnel_token_sealed == sealed
            assert r.json()["console_domain"] == self.ENV_DOMAIN
            # Clearing the token or giving a bad domain is ignored too, not an error.
            r = await h.put(
                "/system/remote-access",
                json=body(console_domain="not a host", tunnel_token=""),
            )
            assert r.status_code == 200, r.text
            assert store.record.tunnel_token_sealed == sealed
            assert store.record.console_domain == CONSOLE
            assert TOKEN not in str(h.audit.events)
        finally:
            await h.close()

    async def test_unlocked_field_still_saves_next_to_a_locked_one(self) -> None:
        store = MemoryRemoteAccessStore()
        h, _ = await self.open(store, console_tunnel_token_set=True)
        try:
            r = await h.put("/system/remote-access", json=body(tunnel_token=None))
            assert r.status_code == 200, r.text
            assert store.record.console_domain == CONSOLE
            assert store.record.tunnel_token_sealed is None
            assert r.json()["enabled"] is True and r.json()["token_set"] is True
        finally:
            await h.close()

    async def test_turns_on_with_environment_domain_and_token_only(self) -> None:
        store = MemoryRemoteAccessStore()
        h, _ = await self.open(store, console_domain=self.ENV_DOMAIN, console_tunnel_token_set=True)
        try:
            r = await h.put("/system/remote-access", json={"enabled": True})
            assert r.status_code == 200, r.text
            out = r.json()
            assert out["enabled"] is True and out["token_set"] is True
            assert out["console_domain"] == self.ENV_DOMAIN
            assert store.record.enabled is True
            assert store.record.console_domain is None
            assert store.record.tunnel_token_sealed is None
        finally:
            await h.close()

    async def test_without_the_environment_turning_on_still_needs_both(self) -> None:
        h = Harness()
        build(h, MemoryRemoteAccessStore())
        await h.open()
        try:
            await h.add_admin()
            await h.sign_in()
            r = await h.put("/system/remote-access", json={"enabled": True})
            assert r.status_code == 422
            assert {"body.console_domain", "body.tunnel_token"} <= set(
                str(field.get("path")) for field in r.json()["error"]["fields"]
            )
        finally:
            await h.close()

    async def test_environment_domain_is_the_console_host(self) -> None:
        h = Harness(console_domain=self.ENV_DOMAIN, console_tunnel_token_set=True)
        store = MemoryRemoteAccessStore(RemoteAccessRecord(enabled=True, console_domain=CONSOLE))
        build(h, store)
        await h.open(f"https://{self.ENV_DOMAIN}")
        try:
            await h.add_admin()
            r = await h.post(
                "/auth/login",
                json={"email": "owner@example.com", "password": "correct horse battery staple"},
                headers=CONSOLE_HEADERS,
            )
            assert r.status_code == 200, r.text
            assert r.headers["set-cookie"].startswith("__Host-scb_pending=")
        finally:
            await h.close()


class TestConsoleRoute:
    async def test_refused_while_remote_access_is_off(self, remote: Any) -> None:
        h, _ = remote
        r = await h.get("/auth/me", headers=CONSOLE_HEADERS)
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "access_denied"

    async def test_route_header_from_an_untrusted_peer_means_nothing(self) -> None:
        h = Harness(trusted_proxies=())
        build(h, MemoryRemoteAccessStore())
        await h.open()
        try:
            r = await h.client.get("/api/v1/auth/me", headers=CONSOLE_HEADERS)  # type: ignore[union-attr]
            assert r.status_code == 401
        finally:
            await h.close()

    async def test_saved_access_needs_a_token_on_the_console_only(self) -> None:
        h = Harness()
        store = MemoryRemoteAccessStore(
            RemoteAccessRecord(
                enabled=True,
                console_domain=CONSOLE,
                tunnel_token_sealed=b"x",
                access_team_domain=TEAM,
                access_aud=AUD,
            )
        )
        build(h, store, jwks=StaticJwks())
        await h.open()
        try:
            c = h.client
            assert c is not None
            assert (await c.get("/api/v1/auth/me")).status_code == 401  # local: no token needed
            r = await c.get("/api/v1/auth/me", headers=CONSOLE_HEADERS)
            assert r.status_code == 403
            bad = {**CONSOLE_HEADERS, "Cf-Access-Jwt-Assertion": make_token(aud="other-aud")}
            assert (await c.get("/api/v1/auth/me", headers=bad)).status_code == 403
            good = {**CONSOLE_HEADERS, "Cf-Access-Jwt-Assertion": make_token()}
            assert (await c.get("/api/v1/auth/me", headers=good)).status_code == 401
        finally:
            await h.close()

    async def test_console_login_gets_host_prefixed_secure_cookies(self) -> None:
        h = Harness()
        store = MemoryRemoteAccessStore(
            RemoteAccessRecord(enabled=True, console_domain=CONSOLE, tunnel_token_sealed=b"x")
        )
        build(h, store)
        await h.open(f"http://{CONSOLE}")
        try:
            await h.add_admin()
            r = await h.post(
                "/auth/login",
                json={"email": "owner@example.com", "password": "correct horse battery staple"},
                headers=CONSOLE_HEADERS,
            )
            assert r.status_code == 200, r.text
            cookie = r.headers["set-cookie"]
            assert cookie.startswith("__Host-scb_pending=")
            assert "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
        finally:
            await h.close()

    async def test_console_origin_must_be_https(self) -> None:
        h = Harness()
        store = MemoryRemoteAccessStore(
            RemoteAccessRecord(enabled=True, console_domain=CONSOLE, tunnel_token_sealed=b"x")
        )
        build(h, store)
        await h.open(f"https://{CONSOLE}")
        try:
            await h.add_admin()
            await h.sign_in()
            headers = {**CONSOLE_HEADERS, "Origin": f"http://{CONSOLE}"}
            r = await h.post("/auth/logout", headers=headers)
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
            headers["Origin"] = f"https://{CONSOLE}"
            assert (await h.post("/auth/logout", headers=headers)).status_code < 400
        finally:
            await h.close()


class TestDomainProbe:
    async def test_https_only_and_redirects_are_not_followed(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

        result = await HttpDomainProbe(httpx.MockTransport(handler)).probe(CONSOLE)
        assert [str(r.url) for r in seen] == [f"https://{CONSOLE}/healthz"]
        assert result.status == 302 and result.location == "http://169.254.169.254/"
        assert HttpDomainProbe.TIMEOUT_S <= 5

    async def test_network_failure_is_a_result(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("slow", request=request)

        result = await HttpDomainProbe(httpx.MockTransport(handler)).probe(CONSOLE)
        assert result.status is None and result.error == "timed out"


# ---- on by default when the environment sets up the console ----

ENV_DOMAIN = "admin.example.org"
# Both CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN set, as compose passes them to api-admin.
ENV: dict[str, Any] = {"console_domain": ENV_DOMAIN, "console_tunnel_token_set": True}
ONLY_DOMAIN: dict[str, Any] = {"console_domain": ENV_DOMAIN}
ONLY_TOKEN: dict[str, Any] = {"console_tunnel_token_set": True}
STORED_ON = RemoteAccessRecord(enabled=True, console_domain=CONSOLE, tunnel_token_sealed=b"x")
STORED_OFF = RemoteAccessRecord(enabled=False, console_domain=CONSOLE, tunnel_token_sealed=b"x")


def admin_config(**overrides: Any) -> AdminConfig:
    return AdminConfig(environment="test", csrf_key=b"k" * 32, **overrides)


class BrokenStore(MemoryRemoteAccessStore):
    """A settings row that cannot be read while `broken`, like a database that is down."""

    def __init__(self, record: RemoteAccessRecord | None = None) -> None:
        super().__init__(record)
        self.broken = True

    async def load(self) -> RemoteAccessRecord:
        if self.broken:
            raise ConnectionError("the database is down")
        return await super().load()


class TestTheRule:
    """A choice saved in the dashboard wins; until there is one, the environment decides."""

    @pytest.mark.parametrize(
        ("stored", "environment", "on"),
        [
            (None, True, True),
            (None, False, False),
            (True, True, True),
            (True, False, True),
            (False, True, False),
            (False, False, False),
        ],
    )
    def test_turned_on(self, stored: bool | None, environment: bool, on: bool) -> None:
        assert RemoteAccessRecord(enabled=stored).turned_on(environment) is on

    def test_a_new_record_has_no_choice_yet(self) -> None:
        assert RemoteAccessRecord().enabled is None

    @pytest.mark.parametrize(
        ("config", "on"), [(ENV, True), (ONLY_DOMAIN, False), (ONLY_TOKEN, False), ({}, False)]
    )
    def test_no_choice_needs_both_environment_values(self, config: Any, on: bool) -> None:
        view = RemoteAccessView.of(RemoteAccessRecord(), admin_config(**config))
        assert view.enabled is on
        assert view.enabled_from_environment is on

    @pytest.mark.parametrize("config", [ENV, ONLY_DOMAIN, ONLY_TOKEN, {}])
    @pytest.mark.parametrize("record", [STORED_ON, STORED_OFF], ids=["on", "off"])
    def test_a_saved_choice_wins_and_is_never_flagged_as_the_environments(
        self, record: RemoteAccessRecord, config: Any
    ) -> None:
        view = RemoteAccessView.of(record, admin_config(**config))
        assert view.enabled is record.enabled
        assert view.enabled_from_environment is False


class TestStoredRow:
    """Only a real true or false in the row is a choice; anything else means "never decided"."""

    @pytest.mark.parametrize(
        ("value", "enabled"),
        [
            ({"enabled": True}, True),
            ({"enabled": False}, False),
            # An older row saved from the dashboard with remote access left off,
            # for example to store Access values: that was a choice, so it stays off.
            (
                {
                    "enabled": False,
                    "console_domain": CONSOLE,
                    "tunnel_token_sealed": None,
                    "access_team_domain": TEAM,
                    "access_aud": AUD,
                },
                False,
            ),
            (None, None),  # no row
            ({}, None),
            ({"console_domain": CONSOLE}, None),
            ({"enabled": None}, None),
            ({"enabled": "yes"}, None),
            ({"enabled": "true"}, None),
            ({"enabled": "false"}, None),
            ({"enabled": ""}, None),
            ({"enabled": 1}, None),
            ({"enabled": 0}, None),
            ({"enabled": 1.0}, None),
            ({"enabled": [True]}, None),
            ({"enabled": {"on": True}}, None),
            # Damaged rows: not an object at all.
            ("enabled", None),
            ([{"enabled": False}], None),
            (42, None),
            (True, None),
            (False, None),
        ],
    )
    def test_decode(self, value: Any, enabled: bool | None) -> None:
        assert SqlRemoteAccessStore.decode(value).enabled is enabled

    def test_damaged_fields_next_to_a_choice_keep_the_choice(self) -> None:
        record = SqlRemoteAccessStore.decode(
            {"enabled": False, "console_domain": 7, "tunnel_token_sealed": "%%not base64%%"}
        )
        assert record == RemoteAccessRecord(enabled=False)

    @pytest.mark.parametrize("enabled", [True, False, None])
    def test_encode_and_decode_keep_the_choice(self, enabled: bool | None) -> None:
        record = RemoteAccessRecord(
            enabled=enabled, console_domain=CONSOLE, tunnel_token_sealed=b"s"
        )
        encoded = SqlRemoteAccessStore.encode(record)
        assert encoded["enabled"] is enabled
        assert SqlRemoteAccessStore.decode(encoded) == record


class TestSettingsInForce:
    async def test_an_unreadable_row_counts_as_off_even_with_the_environment(self) -> None:
        settings = RemoteAccessSettings(admin_config(**ENV), BrokenStore(), FakeClock())
        view = await settings.current()
        assert view.enabled is False and view.enabled_from_environment is False
        # The domain is still known, so requests for it are recognised and refused.
        assert view.is_console_host(ENV_DOMAIN)

    async def test_a_failed_read_is_not_kept_and_the_next_one_recovers(self) -> None:
        store = BrokenStore()
        settings = RemoteAccessSettings(admin_config(**ENV), store, FakeClock())
        assert (await settings.current()).enabled is False
        store.broken = False  # the database is back
        assert (await settings.current()).enabled is True

    async def test_says_once_in_the_log_that_the_environment_turned_it_on(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        clock = FakeClock()
        settings = RemoteAccessSettings(admin_config(**ENV), MemoryRemoteAccessStore(), clock)
        with caplog.at_level(logging.INFO, logger="scb_api.admin.security.remote"):
            await settings.current()
            clock.advance(60)  # past the cache: read again
            settings.invalidate()
            await settings.current()
        lines = [r for r in caplog.records if ENV_DOMAIN in r.getMessage()]
        assert len(lines) == 1
        assert lines[0].levelno == logging.INFO
        assert "CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN" in lines[0].getMessage()

    @pytest.mark.parametrize(
        ("store", "config"),
        [
            (MemoryRemoteAccessStore(STORED_ON), ENV),
            (MemoryRemoteAccessStore(STORED_OFF), ENV),
            (MemoryRemoteAccessStore(), ONLY_DOMAIN),
            (MemoryRemoteAccessStore(), ONLY_TOKEN),
            (MemoryRemoteAccessStore(), {}),
            (BrokenStore(), ENV),
        ],
        ids=["saved-on", "saved-off", "only-domain", "only-token", "neither", "unreadable"],
    )
    async def test_says_nothing_when_the_environment_did_not_decide(
        self, caplog: pytest.LogCaptureFixture, store: MemoryRemoteAccessStore, config: Any
    ) -> None:
        settings = RemoteAccessSettings(admin_config(**config), store, FakeClock())
        with caplog.at_level(logging.INFO, logger="scb_api.admin.security.remote"):
            await settings.current()
        assert not [r for r in caplog.records if r.levelno == logging.INFO]

    async def test_the_line_is_written_at_startup(self, caplog: pytest.LogCaptureFixture) -> None:
        h = Harness(**ENV)
        build(h, MemoryRemoteAccessStore())
        try:
            with caplog.at_level(logging.INFO, logger="scb_api.admin.security.remote"):
                async with h.app.router.lifespan_context(h.app):
                    pass
            assert any(
                f"remote access is on for {ENV_DOMAIN}" in r.getMessage() for r in caplog.records
            )
        finally:
            await h.close()

    async def test_startup_survives_unreadable_settings(self) -> None:
        h = Harness(**ENV)
        build(h, BrokenStore())
        try:
            async with h.app.router.lifespan_context(h.app):
                pass
        finally:
            await h.close()


# The cases for the gate: (stored record, environment, whether console requests get through).
GATE_CASES = [
    pytest.param(RemoteAccessRecord(), ENV, True, id="no-row+both"),
    pytest.param(RemoteAccessRecord(), ONLY_DOMAIN, False, id="no-row+domain-only"),
    pytest.param(RemoteAccessRecord(), ONLY_TOKEN, False, id="no-row+token-only"),
    pytest.param(RemoteAccessRecord(), {}, False, id="no-row+neither"),
    pytest.param(STORED_ON, ENV, True, id="saved-on+env"),
    pytest.param(STORED_ON, {}, True, id="saved-on+no-env"),
    pytest.param(STORED_OFF, ENV, False, id="saved-off+env"),
    pytest.param(STORED_OFF, {}, False, id="saved-off+no-env"),
    pytest.param(SqlRemoteAccessStore.decode({"enabled": False}), ENV, False, id="old-off+env"),
    pytest.param(SqlRemoteAccessStore.decode({"enabled": True}), ENV, True, id="old-on+env"),
    pytest.param(
        SqlRemoteAccessStore.decode({"enabled": True, "console_domain": CONSOLE}),
        {},
        True,
        id="old-on+no-env",
    ),
    pytest.param(
        SqlRemoteAccessStore.decode({"console_domain": CONSOLE}), ENV, True, id="old-missing+env"
    ),
    pytest.param(
        SqlRemoteAccessStore.decode({"console_domain": CONSOLE}), {}, False, id="old-missing+no-env"
    ),
    pytest.param(SqlRemoteAccessStore.decode({"enabled": "yes"}), ENV, True, id="junk-yes+env"),
    pytest.param(SqlRemoteAccessStore.decode({"enabled": "yes"}), {}, False, id="junk-yes+no-env"),
    pytest.param(
        SqlRemoteAccessStore.decode({"enabled": 1}), ONLY_TOKEN, False, id="junk-1+token-only"
    ),
    pytest.param(SqlRemoteAccessStore.decode({"enabled": None}), ENV, True, id="null+env"),
    pytest.param(SqlRemoteAccessStore.decode(["damaged"]), ENV, True, id="damaged+env"),
    pytest.param(SqlRemoteAccessStore.decode("damaged"), {}, False, id="damaged+no-env"),
]


class TestConsoleGate:
    """The console route is let through or refused by the effective setting."""

    @staticmethod
    async def answer(h: Harness, **kw: Any) -> int:
        r = await h.get("/auth/me", **kw)
        if r.status_code == 403:
            assert r.json()["error"]["code"] == "access_denied"
        # 401 means the gate let it through and only the sign-in is missing.
        assert r.status_code in {401, 403}, r.text
        return r.status_code

    @pytest.mark.parametrize(("record", "config", "through"), GATE_CASES)
    async def test_console_route(
        self, record: RemoteAccessRecord, config: Any, through: bool
    ) -> None:
        h = Harness(**config)
        build(h, MemoryRemoteAccessStore(record))
        await h.open()
        try:
            assert await self.answer(h, headers=CONSOLE_HEADERS) == (401 if through else 403)
            assert await self.answer(h) == 401  # the local listener never changes
        finally:
            await h.close()

    @pytest.mark.parametrize(
        ("record", "through"),
        [(RemoteAccessRecord(), True), (STORED_OFF, False), (STORED_ON, True)],
        ids=["no-row", "saved-off", "saved-on"],
    )
    async def test_console_host_from_the_environment(
        self, record: RemoteAccessRecord, through: bool
    ) -> None:
        h = Harness(**ENV)
        build(h, MemoryRemoteAccessStore(record))
        await h.open(f"https://{ENV_DOMAIN}")
        try:
            assert await self.answer(h) == (401 if through else 403)
        finally:
            await h.close()

    async def test_unreadable_settings_fail_closed_on_the_console_only(self) -> None:
        h = Harness(**ENV)
        build(h, BrokenStore())
        await h.open()
        try:
            assert await self.answer(h, headers=CONSOLE_HEADERS) == 403
            assert await self.answer(h, headers={"Host": ENV_DOMAIN}) == 403
            assert await self.answer(h) == 401
        finally:
            await h.close()


class TestConsoleHostOnByEnvironment:
    """Cookies and the Origin check on the console domain when only the environment turned it on."""

    async def open(self, record: RemoteAccessRecord | None = None) -> Harness:
        h = Harness(**ENV)
        build(h, MemoryRemoteAccessStore(record))
        await h.open(f"https://{ENV_DOMAIN}")
        await h.add_admin()
        return h

    async def test_sign_in_gets_host_prefixed_secure_cookies(self) -> None:
        h = await self.open()
        try:
            r = await h.post(
                "/auth/login",
                json={"email": "owner@example.com", "password": "correct horse battery staple"},
                headers=CONSOLE_HEADERS,
            )
            assert r.status_code == 200, r.text
            cookie = r.headers["set-cookie"]
            assert cookie.startswith("__Host-scb_pending=")
            assert "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
        finally:
            await h.close()

    async def test_origin_must_be_the_console_on_https(self) -> None:
        h = await self.open()
        try:
            await h.sign_in()
            for origin in (f"http://{ENV_DOMAIN}", "https://evil.example.net"):
                headers = {**CONSOLE_HEADERS, "Origin": origin}
                r = await h.post("/auth/logout", headers=headers)
                assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
            headers = {**CONSOLE_HEADERS, "Origin": f"https://{ENV_DOMAIN}"}
            assert (await h.post("/auth/logout", headers=headers)).status_code < 400
        finally:
            await h.close()

    async def test_turned_off_the_console_host_sets_no_cookie(self) -> None:
        h = await self.open(RemoteAccessRecord(enabled=False))
        try:
            r = await h.post(
                "/auth/login",
                json={"email": "owner@example.com", "password": "correct horse battery staple"},
            )
            assert r.status_code == 403 and r.json()["error"]["code"] == "access_denied"
            assert "set-cookie" not in r.headers
        finally:
            await h.close()


class TestTurningOffIsRemembered:
    """The dashboard's "Turn off" is saved, wins over the environment and survives a restart."""

    async def start(self, store: MemoryRemoteAccessStore, **config: Any) -> Harness:
        h = Harness(**config)
        build(
            h,
            store,
            connector_status=FakeStatus(),
            domain_probe=FakeProbe(DomainProbeResult(status=200, body="ok\n")),
        )
        await h.open()
        await h.add_admin()
        await h.sign_in()
        return h

    @staticmethod
    def turn_off() -> dict[str, Any]:
        # What the dashboard sends (RemoteForm.toDisable): the values shown, enabled false.
        return {
            "enabled": False,
            "console_domain": ENV_DOMAIN,
            "tunnel_token": None,
            "access_team_domain": None,
            "access_aud": None,
        }

    async def test_round_trip(self) -> None:
        store = MemoryRemoteAccessStore()
        h = await self.start(store, **ENV)
        try:
            out = (await h.get("/system/remote-access")).json()
            assert out["enabled"] is True and out["enabled_from_environment"] is True
            assert (await h.get("/auth/me", headers=CONSOLE_HEADERS)).status_code == 200

            r = await h.put("/system/remote-access", json=self.turn_off())
            assert r.status_code == 200, r.text
            assert r.json()["enabled"] is False
            assert r.json()["enabled_from_environment"] is False
            assert store.record.enabled is False
            assert h.audit.events[-1]["details"]["enabled"] is False
            # Refused at once, without waiting for the cache.
            assert (await h.get("/auth/me", headers=CONSOLE_HEADERS)).status_code == 403
        finally:
            await h.close()

        # A restart with the same .env and the same row: still off.
        h = await self.start(store, **ENV)
        try:
            out = (await h.get("/system/remote-access")).json()
            assert out["enabled"] is False and out["enabled_from_environment"] is False
            assert (await h.get("/auth/me", headers=CONSOLE_HEADERS)).status_code == 403

            # Turning it back on is a saved choice too, no longer the environment's.
            r = await h.put("/system/remote-access", json={**self.turn_off(), "enabled": True})
            assert r.status_code == 200, r.text
            assert r.json()["enabled"] is True
            assert r.json()["enabled_from_environment"] is False
            assert store.record.enabled is True
        finally:
            await h.close()

    async def test_the_sql_encoding_of_the_saved_off_reads_back_as_off(self) -> None:
        store = MemoryRemoteAccessStore()
        h = await self.start(store, **ENV)
        try:
            await h.put("/system/remote-access", json=self.turn_off())
        finally:
            await h.close()
        row = SqlRemoteAccessStore.encode(store.record)
        assert row["enabled"] is False
        reread = SqlRemoteAccessStore.decode(row)
        assert RemoteAccessView.of(reread, admin_config(**ENV)).enabled is False

    async def test_saving_other_fields_with_the_switch_on_keeps_it_on(self) -> None:
        store = MemoryRemoteAccessStore()
        h = await self.start(store, **ENV)
        try:
            body = {**self.turn_off(), "enabled": True, "access_team_domain": TEAM}
            r = await h.put("/system/remote-access", json={**body, "access_aud": AUD})
            assert r.status_code == 200, r.text
            assert r.json()["enabled"] is True and store.record.enabled is True
        finally:
            await h.close()

    async def test_checks_follow_the_effective_setting(self) -> None:
        h = await self.start(MemoryRemoteAccessStore(), **ENV)
        try:
            checks = {c["id"]: c for c in (await h.get("/system/remote-access")).json()["checks"]}
            # On by the environment: missing Access is a problem. The plain cloudflared
            # connector never reports, so its check is "not checked" with a pointer to its logs.
            assert checks["connector"]["state"] == "unknown"
            assert "docker compose logs console-tunnel" in checks["connector"]["detail"]
            assert checks["access"]["state"] == "warn"
            await h.put("/system/remote-access", json=self.turn_off())
            checks = {c["id"]: c for c in (await h.get("/system/remote-access")).json()["checks"]}
            assert checks["connector"]["state"] == "unknown"
            assert checks["connector"]["detail"] == "Remote access is off."
            assert checks["access"]["state"] == "unknown"
        finally:
            await h.close()

    @pytest.mark.parametrize("config", [ONLY_DOMAIN, ONLY_TOKEN, {}])
    async def test_without_both_environment_values_it_starts_off(self, config: Any) -> None:
        h = await self.start(MemoryRemoteAccessStore(), **config)
        try:
            out = (await h.get("/system/remote-access")).json()
            assert out["enabled"] is False and out["enabled_from_environment"] is False
        finally:
            await h.close()

    async def test_a_store_that_fails_on_read_is_an_error_not_a_guess(self) -> None:
        store = BrokenStore()
        store.broken = False
        h = await self.start(store, **ENV)
        try:
            store.broken = True
            r = await h.get("/system/remote-access")
            assert r.status_code == 500
        finally:
            await h.close()


# ---- the console-tunnel supervisor ----


class FakeProcess:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated = False

    async def wait(self) -> int:
        assert self.returncode is not None
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9


class FakeLauncher:
    def __init__(self) -> None:
        self.started: list[tuple[str, FakeProcess]] = []
        self.fail: OSError | None = None

    async def start(self, token: str) -> FakeProcess:
        if self.fail:
            raise self.fail
        process = FakeProcess()
        self.started.append((token, process))
        return process


class FakeReadiness:
    def __init__(self, connections: int | None = 2) -> None:
        self.value = connections

    async def connections(self) -> int | None:
        return self.value


class Tunnel:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.sealer = FakeSealer()
        self.store = MemoryRemoteAccessStore()
        self.status = FakeStatus()
        self.launcher = FakeLauncher()
        self.readiness = FakeReadiness()
        self.sup = ConsoleTunnelSupervisor(
            self.store,
            self.sealer,
            self.status,
            self.launcher,
            self.readiness,
            self.clock,
            poll_s=10,
        )

    def enable(self, token: str = TOKEN) -> None:
        self.store.record = RemoteAccessRecord(
            enabled=True,
            console_domain=CONSOLE,
            tunnel_token_sealed=self.sealer.seal(token.encode(), TOKEN_CONTEXT),
        )


class TestSupervisor:
    async def test_off_reports_stopped_with_a_ttl(self) -> None:
        t = Tunnel()
        status = await t.sup.step()
        assert (status.state, status.detail) == ("stopped", "Remote access is off.")
        assert t.status.ttl == 30 and t.launcher.started == []

    async def test_starts_connects_and_restarts_on_a_new_token(self) -> None:
        t = Tunnel()
        t.enable()
        assert (await t.sup.step()).state == "connected"
        assert [tok for tok, _ in t.launcher.started] == [TOKEN]
        await t.sup.step()
        assert len(t.launcher.started) == 1  # same token: left running
        t.enable("eyJi" + "y" * 60)
        await t.sup.step()
        first, second = t.launcher.started
        assert first[1].terminated and second[0] == "eyJi" + "y" * 60

    async def test_exits_back_off_and_restart(self) -> None:
        t = Tunnel()
        t.enable()
        await t.sup.step()
        t.launcher.started[0][1].returncode = 1
        status = await t.sup.step()
        assert status.state == "error" and "restarting in 1 s" in (status.detail or "")
        t.clock.advance(1)
        await t.sup.step()
        assert len(t.launcher.started) == 2
        t.launcher.started[1][1].returncode = 1
        status = await t.sup.step()
        assert "restarting in 2 s" in (status.detail or "")

    async def test_disabling_stops_it(self) -> None:
        t = Tunnel()
        t.enable()
        await t.sup.step()
        t.store.record.enabled = False
        assert (await t.sup.step()).state == "stopped"
        assert t.launcher.started[0][1].terminated

    async def test_missing_binary_and_bad_token(self) -> None:
        t = Tunnel()
        t.enable()
        t.launcher.fail = FileNotFoundError()
        status = await t.sup.step()
        assert status.state == "error" and "not installed" in (status.detail or "")
        t.store.record.tunnel_token_sealed = b"garbage"
        assert (await t.sup.step()).state == "error"

    async def test_stop_signal_stops_cloudflared_and_withdraws_the_report(self) -> None:
        t = Tunnel()
        t.enable()
        await t.sup.step()
        stop = asyncio.Event()
        stop.set()
        await t.sup.run(stop)
        assert t.launcher.started[0][1].terminated and t.status.cleared

    async def test_environment_token_is_used_instead_of_the_stored_one(self) -> None:
        t = Tunnel()
        env = "eyJlbnYi" + "e" * 60
        t.sup = ConsoleTunnelSupervisor(
            t.store,
            t.sealer,
            t.status,
            t.launcher,
            t.readiness,
            t.clock,
            env_token=SecretStr(env),
            poll_s=10,
        )
        assert (await t.sup.step()).detail == "Remote access is off."
        assert t.launcher.started == []
        t.store.record = RemoteAccessRecord(enabled=True)  # nothing stored at all
        assert (await t.sup.step()).state == "connected"
        t.enable()  # a stored token changes nothing
        await t.sup.step()
        assert [tok for tok, _ in t.launcher.started] == [env]
        t.store.record.tunnel_token_sealed = b"garbage"  # never opened
        assert (await t.sup.step()).state == "connected"

    def test_token_goes_only_in_the_environment(self) -> None:
        launcher = CloudflaredLauncher(environ={"PATH": "/bin", "APP_MASTER_KEY": "secret"})
        assert TOKEN not in " ".join(launcher.argv())
        env = launcher.environment(TOKEN)
        assert env["TUNNEL_TOKEN"] == TOKEN and "APP_MASTER_KEY" not in env


class TestSupervisorFollowsTheEnvironmentDefault:
    """The old console-tunnel supervisor uses the same rule as the admin app."""

    ENV_TOKEN = "eyJlbnYi" + "e" * 60

    def supervisor(self, t: Tunnel, *, domain: bool = True, token: bool = True) -> None:
        t.sup = ConsoleTunnelSupervisor(
            t.store,
            t.sealer,
            t.status,
            t.launcher,
            t.readiness,
            t.clock,
            env_domain=ENV_DOMAIN if domain else None,
            env_token=SecretStr(self.ENV_TOKEN) if token else None,
            poll_s=10,
        )

    async def test_no_row_with_both_runs_the_environment_token(self) -> None:
        t = Tunnel()
        self.supervisor(t)
        assert (await t.sup.step()).state == "connected"
        assert [tok for tok, _ in t.launcher.started] == [self.ENV_TOKEN]

    @pytest.mark.parametrize(("domain", "token"), [(True, False), (False, True), (False, False)])
    async def test_no_row_without_both_stays_off(self, domain: bool, token: bool) -> None:
        t = Tunnel()
        self.supervisor(t, domain=domain, token=token)
        assert (await t.sup.step()).detail == "Remote access is off."
        assert t.launcher.started == []

    async def test_a_saved_off_wins_and_stops_a_running_connector(self) -> None:
        t = Tunnel()
        self.supervisor(t)
        await t.sup.step()
        t.store.record = RemoteAccessRecord(enabled=False)
        status = await t.sup.step()
        assert (status.state, status.detail) == ("stopped", "Remote access is off.")
        assert t.launcher.started[0][1].terminated

    async def test_junk_in_the_row_counts_as_no_choice(self) -> None:
        t = Tunnel()
        self.supervisor(t)
        t.store.record = SqlRemoteAccessStore.decode({"enabled": "yes"})
        assert (await t.sup.step()).state == "connected"

    async def test_unreadable_settings_leave_things_as_they_are(self) -> None:
        t = Tunnel()
        t.store = BrokenStore()
        self.supervisor(t)
        status = await t.sup.step()
        assert status.state == "stopped" and t.launcher.started == []
        assert status.detail == "Could not read the remote access settings."
