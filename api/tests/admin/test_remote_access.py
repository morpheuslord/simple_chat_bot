"""Remote access: the endpoints, the console route rules and the console-tunnel supervisor."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from scb_api.admin import AdminAppFactory
from scb_api.admin.ports import ConnectorStatus, DomainProbeResult, RemoteAccessRecord
from scb_api.admin.services.remote_access import (
    TOKEN_CONTEXT,
    CloudflaredLauncher,
    ConsoleTunnelSupervisor,
    HttpDomainProbe,
    MemoryRemoteAccessStore,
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
