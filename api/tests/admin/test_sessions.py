"""The caller's own sessions: listing, revoking, idle timeout and the device label."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from ipaddress import ip_network
from typing import Any
from uuid import uuid4

import pytest
from scb_api.admin import AdminAppFactory
from scb_api.admin.ports import RemoteAccessRecord
from scb_api.admin.security.devices import device_label
from scb_api.admin.security.sessions import SessionManager
from scb_api.admin.services.remote_access import MemoryRemoteAccessStore

from .conftest import EMAIL, Harness

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
)
OTHER_EMAIL = "other@example.com"

Browser = Callable[..., Awaitable[Harness]]


@pytest.fixture
async def browser(harness: Harness) -> AsyncIterator[Browser]:
    """Signs in from another browser on the same app, with its own user agent."""
    opened: list[Harness] = []

    async def make(user_agent: str = IPHONE, email: str = EMAIL, **headers: str) -> Harness:
        other = copy.copy(harness)
        await other.open()
        assert other.client
        other.client.headers.update({"User-Agent": user_agent, **headers})
        other.csrf = None
        await other.sign_in(email)
        opened.append(other)
        return other

    yield make
    for other in opened:
        assert other.client
        await other.client.aclose()


@pytest.fixture
async def two(harness: Harness, browser: Browser) -> tuple[Harness, Harness]:
    """The same owner signed in on Firefox (the harness) and on an iPhone."""
    await harness.add_admin()
    assert harness.client
    harness.client.headers["User-Agent"] = FIREFOX
    await harness.sign_in()
    return harness, await browser()


def items(body: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = body["items"]
    return result


class TestDeviceLabel:
    @pytest.mark.parametrize(
        ("ua", "label"),
        [
            (FIREFOX, "Firefox on Linux"),
            (IPHONE, "Safari on iPhone"),
            (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
                " Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
                "Edge on Windows",
            ),
            (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Chrome on macOS",
            ),
            (
                "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko)"
                " Chrome/131.0.0.0 Mobile Safari/537.36",
                "Chrome on Android",
            ),
            (
                "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko)"
                " Chrome/131.0.0.0 Safari/537.36",
                "Chrome on ChromeOS",
            ),
            (
                "Mozilla/5.0 (Windows NT 10.0; Microsoft Outlook 16.0.17126; Win64; x64)",
                "Unknown browser on Windows",
            ),
            ("curl/8.5.0", "curl"),
            ("Mozilla/5.0 (X11; Linux x86_64)", "Unknown browser on Linux"),
            ("", "Unknown browser"),
            (None, "Unknown browser"),
            ("\x00<script>" * 1000, "Unknown browser"),
        ],
    )
    def test_labels(self, ua: str | None, label: str) -> None:
        assert device_label(ua) == label


class TestList:
    async def test_lists_both_sessions_current_first(self, two: tuple[Harness, Harness]) -> None:
        desk, phone = two
        r = await phone.get("/auth/sessions")
        assert r.status_code == 200
        body = r.json()
        assert body["idle_timeout_s"] == 30 * 60 and body["absolute_timeout_s"] == 12 * 3600
        rows = items(body)
        assert [(s["current"], s["device"]) for s in rows] == [
            (True, "Safari on iPhone"),
            (False, "Firefox on Linux"),
        ]
        first = rows[0]
        assert first["route"] == "local" and first["user_agent"] == IPHONE
        assert set(first) == {
            "id",
            "current",
            "device",
            "ip",
            "user_agent",
            "route",
            "created_at",
            "last_seen_at",
            "expires_at",
        }
        mine = [s["current"] for s in items((await desk.get("/auth/sessions")).json())]
        assert mine == [True, False]

    async def test_only_own_sessions_are_listed(
        self, two: tuple[Harness, Harness], browser: Browser
    ) -> None:
        desk, _ = two
        await desk.add_admin(OTHER_EMAIL)
        stranger = await browser(email=OTHER_EMAIL)
        assert len(items((await stranger.get("/auth/sessions")).json())) == 1
        assert len(items((await desk.get("/auth/sessions")).json())) == 2

    async def test_expired_and_idle_sessions_are_left_out(
        self, two: tuple[Harness, Harness]
    ) -> None:
        desk, _ = two
        # The phone goes quiet; the desk keeps working every ten minutes.
        for _ in range(4):
            desk.clock.advance(10 * 60)
            assert (await desk.get("/auth/me")).status_code == 200
        rows = items((await desk.get("/auth/sessions")).json())
        assert [s["device"] for s in rows] == ["Firefox on Linux"]
        assert len(desk.sessions.rows) == 2  # still stored until purged or used

    async def test_a_new_sign_in_purges_expired_and_idle_sessions(
        self, two: tuple[Harness, Harness], browser: Browser
    ) -> None:
        desk, _ = two
        await desk.add_admin(OTHER_EMAIL)
        # Both browsers go quiet past the idle limit; then someone else signs in.
        desk.clock.advance(30 * 60 + 1)
        await browser(email=OTHER_EMAIL)
        assert [r.user_agent for r in desk.sessions.rows.values()] == [IPHONE]
        assert (await desk.get("/auth/me")).status_code == 401

    async def test_without_an_idle_limit_only_expired_sessions_are_purged(self) -> None:
        h = await Harness(session_idle_ttl_s=0).open()
        try:
            await h.add_admin()
            await h.sign_in()
            h.clock.advance(11 * 3600)
            await h.sign_in()
            assert len(h.sessions.rows) == 2  # quiet for 11 hours, but not expired
            h.clock.advance(3600)
            await h.sign_in()
            assert len(h.sessions.rows) == 2  # the first one passed its 12 hours
        finally:
            await h.close()

    async def test_needs_a_session(self, harness: Harness) -> None:
        assert (await harness.get("/auth/sessions")).status_code == 401


class TestRoute:
    async def test_console_route_is_recorded_from_a_trusted_proxy(self) -> None:
        # The console route is refused while remote access is off, so turn it on.
        h = Harness()
        h.services.remote_access = MemoryRemoteAccessStore(
            RemoteAccessRecord(
                enabled=True, console_domain="console.example.com", tunnel_token_sealed=b"x"
            )
        )
        h.app = AdminAppFactory(h.config, h.services).build()
        await h.open()
        try:
            await h.add_admin()
            assert h.client
            h.client.headers.update({"User-Agent": FIREFOX, "X-SCB-Route": "console"})
            await h.sign_in()
            assert items((await h.get("/auth/sessions")).json())[0]["route"] == "console"
        finally:
            await h.close()

    async def test_claimed_route_from_anyone_else_is_ignored(self) -> None:
        h = await Harness(trusted_proxies=(ip_network("10.9.9.9/32"),)).open()
        try:
            await h.add_admin()
            assert h.client
            h.client.headers["X-SCB-Route"] = "console"
            await h.sign_in()
            assert items((await h.get("/auth/sessions")).json())[0]["route"] == "local"
        finally:
            await h.close()


class TestActivity:
    async def test_last_seen_moves_at_most_once_a_minute(self, signed_in: Harness) -> None:
        (row,) = signed_in.sessions.rows.values()
        start = row.last_seen_at
        signed_in.clock.advance(59)
        await signed_in.get("/auth/me")
        assert row.last_seen_at == start
        signed_in.clock.advance(1)
        await signed_in.get("/auth/me")
        assert row.last_seen_at == start + timedelta(seconds=60)

    async def test_idle_for_thirty_minutes_ends_the_session(self, signed_in: Harness) -> None:
        signed_in.clock.advance(30 * 60 + 1)
        r = await signed_in.get("/auth/me")
        assert r.status_code == 401 and r.json()["error"]["code"] == "session_expired"
        assert not signed_in.sessions.rows

    async def test_activity_keeps_it_alive_until_the_absolute_limit(
        self, signed_in: Harness
    ) -> None:
        for _ in range(12 * 3 - 1):
            signed_in.clock.advance(20 * 60)
            assert (await signed_in.get("/auth/me")).status_code == 200
        signed_in.clock.advance(20 * 60)
        r = await signed_in.get("/auth/me")
        assert r.status_code == 401 and r.json()["error"]["code"] == "session_expired"

    async def test_idle_timeout_can_be_switched_off(self) -> None:
        h = await Harness(session_idle_ttl_s=0).open()
        try:
            await h.add_admin()
            await h.sign_in()
            h.clock.advance(11 * 3600)
            assert (await h.get("/auth/me")).status_code == 200
            assert (await h.get("/auth/sessions")).json()["idle_timeout_s"] == 0
        finally:
            await h.close()

    def test_touch_interval(self) -> None:
        assert timedelta(seconds=60) == SessionManager.TOUCH_EVERY


class TestRevoke:
    async def test_revoking_another_session_signs_that_browser_out(
        self, two: tuple[Harness, Harness]
    ) -> None:
        desk, phone = two
        other = items((await desk.get("/auth/sessions")).json())[1]
        r = await desk.delete(f"/auth/sessions/{other['id']}")
        assert r.status_code == 204 and "set-cookie" not in r.headers
        assert (await phone.get("/auth/me")).status_code == 401
        assert (await desk.get("/auth/me")).status_code == 200
        events = [e for e in desk.audit.events if e["event"] == "admin.auth.session_revoked"]
        assert len(events) == 1 and events[0]["details"]["current"] is False

    async def test_revoking_the_current_session_signs_out_and_clears_cookies(
        self, signed_in: Harness
    ) -> None:
        (mine,) = items((await signed_in.get("/auth/sessions")).json())
        r = await signed_in.delete(f"/auth/sessions/{mine['id']}")
        assert r.status_code == 204
        cleared = r.headers.get_list("set-cookie")
        assert any(c.startswith("__Host-scb_session=") for c in cleared)
        assert all("max-age=0" in c.lower() or "expires=" in c.lower() for c in cleared)
        assert (await signed_in.get("/auth/me")).status_code == 401

    async def test_someone_elses_or_unknown_session_is_not_found(
        self, two: tuple[Harness, Harness], browser: Browser
    ) -> None:
        desk, phone = two
        await desk.add_admin(OTHER_EMAIL)
        stranger = await browser(email=OTHER_EMAIL)
        theirs = items((await desk.get("/auth/sessions")).json())[0]["id"]
        for target in (theirs, str(uuid4())):
            r = await stranger.delete(f"/auth/sessions/{target}")
            assert r.status_code == 404
        assert (await desk.get("/auth/me")).status_code == 200
        assert (await stranger.delete("/auth/sessions/not-a-uuid")).status_code == 422
        assert phone.sessions.rows and len(phone.sessions.rows) == 3

    async def test_revoke_others_keeps_only_this_one(
        self, two: tuple[Harness, Harness], browser: Browser
    ) -> None:
        desk, phone = two
        third = await browser(FIREFOX)
        r = await desk.post("/auth/sessions/revoke-others")
        assert r.status_code == 200 and r.json() == {"revoked": 2}
        assert (await phone.get("/auth/me")).status_code == 401
        assert (await third.get("/auth/me")).status_code == 401
        assert [s["current"] for s in items((await desk.get("/auth/sessions")).json())] == [True]
        again = await desk.post("/auth/sessions/revoke-others")
        assert again.json() == {"revoked": 0}
        events = [e for e in desk.audit.events if e["event"] == "admin.auth.sessions_revoked"]
        assert [e["details"]["revoked"] for e in events] == [2, 0]

    async def test_changes_need_the_csrf_token(self, two: tuple[Harness, Harness]) -> None:
        desk, phone = two
        other = items((await desk.get("/auth/sessions")).json())[1]["id"]
        for r in (
            await desk.delete(f"/auth/sessions/{other}", csrf=False),
            await desk.post("/auth/sessions/revoke-others", csrf=False),
            await desk.post("/auth/sessions/revoke-others", headers={"X-CSRF-Token": "x"}),
        ):
            assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
        assert (await phone.get("/auth/me")).status_code == 200
