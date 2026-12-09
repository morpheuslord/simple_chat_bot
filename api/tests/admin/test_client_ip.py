"""Which address the admin API believes the caller has."""

from __future__ import annotations

import base64
from ipaddress import ip_network
from typing import Any, ClassVar

import pytest
from pydantic import ValidationError
from scb_api.admin import AdminConfig
from scb_api.admin.security.guard import ClientIp
from scb_core.settings import DEFAULT_TRUSTED_PROXIES, AppSettings
from starlette.requests import Request

from .conftest import EMAIL, PASSWORD, Harness

NGINX = "172.18.0.5"  # the dashboard container on the docker bridge


def config(**overrides: Any) -> AdminConfig:
    return AdminConfig(**{"environment": "test", "csrf_key": b"k" * 32, **overrides})


def request(peer: str | None, headers: dict[str, str] | None = None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": (peer, 1234) if peer is not None else None,
    }
    return Request(scope)


class TestClientIp:
    def test_trusted_proxy_is_believed(self) -> None:
        ip = ClientIp(config()).of(request(NGINX, {"X-Forwarded-For": "203.0.113.7"}))
        assert ip == "203.0.113.7"

    def test_spoofed_header_from_an_untrusted_peer_is_ignored(self) -> None:
        r = request("198.51.100.4", {"X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(config()).of(r) == "198.51.100.4"

    def test_untrusted_peer_cannot_use_cf_connecting_ip_either(self) -> None:
        cfg = config(cf_access_team_domain="acme.cloudflareaccess.com", cf_access_aud="a")
        r = request("198.51.100.4", {"Cf-Connecting-IP": "203.0.113.7"})
        assert ClientIp(cfg).of(r) == "198.51.100.4"

    def test_trusted_peer_without_a_header_is_the_caller(self) -> None:
        assert ClientIp(config()).of(request(NGINX)) == NGINX

    def test_last_forwarded_entry_wins(self) -> None:
        """Only the entry the trusted proxy wrote counts; earlier ones are client text."""
        r = request(NGINX, {"X-Forwarded-For": "1.1.1.1, 203.0.113.7"})
        assert ClientIp(config()).of(r) == "203.0.113.7"

    def test_cf_connecting_ip_preferred_when_access_is_on(self) -> None:
        cfg = config(cf_access_team_domain="acme.cloudflareaccess.com", cf_access_aud="a")
        r = request(NGINX, {"Cf-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "172.18.0.9"})
        assert ClientIp(cfg).of(r) == "203.0.113.9"

    def test_cf_connecting_ip_ignored_when_access_is_off(self) -> None:
        r = request(NGINX, {"Cf-Connecting-IP": "203.0.113.9", "X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(config()).of(r) == "203.0.113.7"

    def test_bad_cf_header_falls_back_to_forwarded_for(self) -> None:
        cfg = config(cf_access_team_domain="acme.cloudflareaccess.com", cf_access_aud="a")
        r = request(NGINX, {"Cf-Connecting-IP": "nope", "X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(cfg).of(r) == "203.0.113.7"

    @pytest.mark.parametrize(
        "value",
        [
            "",
            " ",
            ",",
            "garbage",
            "203.0.113.7:8080",
            "[2001:db8::1]:443",
            "999.1.1.1",
            "203.0.113.7, garbage",
            "unknown",
            "1" * 5000,
            "203.0.113.7\x00",
            "<script>",
        ],
    )
    def test_garbage_header_falls_back_to_the_peer(self, value: str) -> None:
        assert ClientIp(config()).of(request(NGINX, {"X-Forwarded-For": value})) == NGINX

    def test_ipv4_mapped_addresses_are_unwrapped(self) -> None:
        r = request("::ffff:172.18.0.5", {"X-Forwarded-For": "::ffff:203.0.113.7"})
        assert ClientIp(config()).of(r) == "203.0.113.7"

    def test_ipv6_caller_through_a_trusted_proxy(self) -> None:
        r = request("fd00::5", {"X-Forwarded-For": "2001:db8::42"})
        assert ClientIp(config()).of(r) == "2001:db8::42"

    @pytest.mark.parametrize("peer", [None, "", "testclient", "not-an-ip"])
    def test_unknown_peer_gives_none_and_never_trusts_headers(self, peer: str | None) -> None:
        r = request(peer, {"X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(config()).of(r) is None

    def test_no_trusted_proxies_means_headers_are_never_read(self) -> None:
        r = request("127.0.0.1", {"X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(config(trusted_proxies=())).of(r) == "127.0.0.1"

    def test_custom_trusted_network(self) -> None:
        cfg = config(trusted_proxies=(ip_network("198.51.100.0/24"),))
        assert ClientIp(cfg).of(request("198.51.100.4", {"X-Forwarded-For": "1.2.3.4"})) == (
            "1.2.3.4"
        )
        assert ClientIp(cfg).of(request(NGINX, {"X-Forwarded-For": "1.2.3.4"})) == NGINX

    def test_header_can_be_switched_off(self) -> None:
        r = request(NGINX, {"X-Forwarded-For": "203.0.113.7"})
        assert ClientIp(config(client_ip_header=None)).of(r) == NGINX

    def test_public_addresses_are_not_trusted_by_default(self) -> None:
        for peer in ("8.8.8.8", "2001:4860:4860::8888", "100.64.0.1"):
            assert ClientIp(config()).of(request(peer, {"X-Forwarded-For": "1.2.3.4"})) == peer


class TestThroughTheApp:
    """The Harness client connects from 127.0.0.1, which counts as the trusted nginx."""

    async def test_one_noisy_caller_cannot_lock_out_everyone(self, harness: Harness) -> None:
        await harness.add_admin()
        for i in range(20):
            await harness.post(
                "/auth/login",
                json={"email": f"u{i}@example.com", "password": "pw"},
                headers={"X-Forwarded-For": "203.0.113.66"},
            )
        noisy = await harness.post(
            "/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"X-Forwarded-For": "203.0.113.66"},
        )
        assert noisy.status_code == 429
        other = await harness.post(
            "/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"X-Forwarded-For": "198.51.100.1"},
        )
        assert other.status_code == 200

    async def test_audit_rows_carry_the_real_caller(self, harness: Harness) -> None:
        await harness.add_admin()
        await harness.post(
            "/auth/login",
            json={"email": EMAIL, "password": "wrong-wrong-wrong"},
            headers={"X-Forwarded-For": "203.0.113.5"},
        )
        assert harness.audit.events[-1]["ip"] == "203.0.113.5"


class TestSettings:
    BASE: ClassVar[dict[str, Any]] = {
        "database_url": "postgresql+asyncpg://u:p@h/db",
        "redis_url": "redis://h:6379/0",
        "app_master_key": base64.b64encode(b"m" * 32).decode(),
        "chat_domain": "chat.example.com",
    }

    def test_default_trusts_private_and_loopback_networks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ADMIN_TRUSTED_PROXIES", raising=False)
        assert AppSettings(**self.BASE).admin_trusted_proxies == DEFAULT_TRUSTED_PROXIES

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("172.18.0.0/16", ("172.18.0.0/16",)),
            (" 10.1.0.0/16 , fd00::/8 ", ("10.1.0.0/16", "fd00::/8")),
            ("", ()),
            (",,", ()),
            ("192.0.2.1", ("192.0.2.1/32",)),
        ],
    )
    def test_comma_separated_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: tuple[str, ...]
    ) -> None:
        monkeypatch.setenv("ADMIN_TRUSTED_PROXIES", raw)
        got = AppSettings(**self.BASE).admin_trusted_proxies
        assert tuple(str(n) for n in got) == expected

    @pytest.mark.parametrize("raw", ["garbage", "10.0.0.1/8", "10.0.0.0/33", "10.0.0.0/8,nope"])
    def test_bad_networks_are_refused(self, monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
        monkeypatch.setenv("ADMIN_TRUSTED_PROXIES", raw)
        with pytest.raises(ValidationError):
            AppSettings(**self.BASE)
