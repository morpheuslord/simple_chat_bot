"""Optional two-factor: skipping it at login, setting it up or turning it off later,
and the per-user and install-wide rules that make it required again."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
import pyotp
import pytest
from scb_api.admin.schemas.providers import (
    EnvironmentInfo,
    GatewayPolicy,
    SettingsDefaults,
    SettingsOut,
)
from scb_core.db.enums import AdminRole

from .conftest import EMAIL, PASSWORD, Harness

SECOND = "second@example.com"


async def password_step(h: Harness, email: str = EMAIL) -> httpx.Response:
    r = await h.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    h.csrf = r.json()["csrf_token"]
    return r


async def skip_in(h: Harness, email: str = EMAIL) -> httpx.Response:
    """Password, then skip two-factor. Returns the skip response."""
    await password_step(h, email)
    r = await h.post("/auth/totp/skip")
    assert r.status_code == 200, r.text
    h.csrf = r.json()["csrf_token"]
    return r


def events(h: Harness) -> list[str]:
    return [e["event"] for e in h.audit.events]


def sessions_of(h: Harness, admin_id: Any) -> int:
    return sum(r.admin_id == admin_id for r in h.sessions.rows.values())


def require_for_everyone(h: Harness, on: bool = True) -> None:
    h.stubs["settings"].totp_required_for_all.return_value = on


def pending_cookie(h: Harness) -> tuple[str, str]:
    assert h.client
    name = next(n for n in h.client.cookies if n.endswith("scb_pending"))
    return name, h.client.cookies[name]


Client = Callable[[], Awaitable[Harness]]


@pytest.fixture
async def another_client(harness: Harness) -> AsyncIterator[Client]:
    """A second browser on the same app, directory and sessions."""
    opened: list[Harness] = []

    async def make() -> Harness:
        other = copy.copy(harness)
        await other.open()
        other.csrf = None
        opened.append(other)
        return other

    yield make
    for other in opened:
        assert other.client
        await other.client.aclose()


# ---- which login status each account gets ----


class TestLoginStatus:
    async def test_new_user_is_offered_setup(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        assert (await password_step(harness)).json()["status"] == "totp_setup_offered"

    async def test_per_user_requirement_forces_setup(self, harness: Harness) -> None:
        await harness.add_admin(totp=False, totp_required=True)
        assert (await password_step(harness)).json()["status"] == "totp_setup_required"

    async def test_install_wide_requirement_forces_setup(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        require_for_everyone(harness)
        assert (await password_step(harness)).json()["status"] == "totp_setup_required"

    @pytest.mark.parametrize("required", [False, True])
    async def test_enrolled_users_always_give_a_code(
        self, harness: Harness, required: bool
    ) -> None:
        await harness.add_admin(totp=True, totp_required=required)
        assert (await password_step(harness)).json()["status"] == "totp_required"

    async def test_wrong_password_never_reveals_the_two_factor_state(
        self, harness: Harness
    ) -> None:
        await harness.add_admin(totp=False)
        r = await harness.post("/auth/login", json={"email": EMAIL, "password": "nope"})
        assert r.status_code == 401
        assert "status" not in r.json()


# ---- skipping at login ----


class TestSkip:
    async def test_skip_signs_in_without_two_factor(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        r = await skip_in(harness)
        body = r.json()
        assert body["admin"]["email"] == EMAIL
        assert body["admin"]["totp_enrolled"] is False
        assert body["admin"]["totp_enforced"] is False
        assert "scb_session" in r.headers.get("set-cookie", "")
        assert rec.totp_secret_sealed is None
        me = await harness.get("/auth/me")
        assert me.status_code == 200
        assert (await harness.get("/bots")).status_code == 200
        assert events(harness)[-2:] == ["admin.auth.totp_skipped", "admin.auth.login"]
        assert harness.audit.events[-1]["admin_id"] == rec.id

    async def test_skip_after_opening_setup_saves_nothing(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        assert (await harness.post("/auth/totp/setup")).status_code == 200
        assert (await harness.post("/auth/totp/skip")).status_code == 200
        assert rec.totp_secret_sealed is None

    async def test_enrolled_user_cannot_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=True)
        await password_step(harness)
        r = await harness.post("/auth/totp/skip")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "totp_required"
        assert sessions_of(harness, rec.id) == 0
        assert events(harness)[-1] == "admin.auth.totp_skip_refused"
        # The pending login is untouched, so the code still works.
        ok = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code()})
        assert ok.status_code == 200

    async def test_per_user_requirement_refuses_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False, totp_required=True)
        await password_step(harness)
        r = await harness.post("/auth/totp/skip")
        assert r.status_code == 403 and r.json()["error"]["code"] == "totp_required"
        assert sessions_of(harness, rec.id) == 0

    async def test_install_wide_requirement_refuses_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        require_for_everyone(harness)
        await password_step(harness)
        assert (await harness.post("/auth/totp/skip")).status_code == 403
        assert sessions_of(harness, rec.id) == 0

    @pytest.mark.parametrize("how", ["per_user", "everyone"])
    async def test_requirement_switched_on_after_the_password_refuses_skip(
        self, harness: Harness, how: str
    ) -> None:
        """The login said "offered"; the skip checks again and does not trust that."""
        rec = await harness.add_admin(totp=False)
        assert (await password_step(harness)).json()["status"] == "totp_setup_offered"
        if how == "per_user":
            await harness.directory.set_totp_required(rec.id, True)
        else:
            require_for_everyone(harness)
        assert (await harness.post("/auth/totp/skip")).status_code == 403
        assert sessions_of(harness, rec.id) == 0
        # Setting up is still possible from the same pending login.
        setup = await harness.post("/auth/totp/setup")
        code = harness.fresh_code(setup.json()["secret"])
        assert (await harness.post("/auth/totp/verify", json={"code": code})).status_code == 200

    async def test_enrolled_between_password_and_skip_refuses_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        sealed = harness.sealer.seal(b"JBSWY3DPEHPK3PXP", b"admins.totp:" + str(rec.id).encode())
        await harness.directory.set_totp_secret(rec.id, sealed)
        assert (await harness.post("/auth/totp/skip")).status_code == 403

    async def test_replayed_skip_is_refused(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        name, token = pending_cookie(harness)
        csrf = harness.csrf
        assert (await harness.post("/auth/totp/skip")).status_code == 200
        assert harness.client
        harness.client.cookies.set(name, token)
        harness.csrf = csrf
        again = await harness.post("/auth/totp/skip")
        assert again.status_code == 401
        assert sessions_of(harness, rec.id) == 1

    async def test_expired_pending_login_cannot_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        harness.clock.advance(harness.config.pending_ttl_s + 1)
        assert (await harness.post("/auth/totp/skip")).status_code == 401
        assert sessions_of(harness, rec.id) == 0

    async def test_skip_without_a_login_is_unauthenticated(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        r = await harness.post("/auth/totp/skip", csrf=False)
        assert r.status_code == 401

    async def test_skip_without_csrf_is_refused(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        r = await harness.post("/auth/totp/skip", csrf=False)
        assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
        forged = await harness.post("/auth/totp/skip", headers={"X-CSRF-Token": "forged"})
        assert forged.status_code == 403
        assert sessions_of(harness, rec.id) == 0

    async def test_skip_from_another_site_is_refused(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await password_step(harness)
        r = await harness.post("/auth/totp/skip", headers={"Origin": "https://evil.example"})
        assert r.status_code == 403

    async def test_session_cookie_is_not_a_pending_login(self, harness: Harness) -> None:
        """Signed in already: there is nothing to skip, and the session is no pending token."""
        await harness.add_admin(totp=False)
        await skip_in(harness)
        assert (await harness.post("/auth/totp/skip")).status_code == 401

    async def test_switched_off_user_cannot_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        harness.directory.rows[rec.id].is_active = False
        assert (await harness.post("/auth/totp/skip")).status_code == 401
        assert sessions_of(harness, rec.id) == 0

    async def test_deleted_user_cannot_skip(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await password_step(harness)
        harness.directory.rows.pop(rec.id)
        assert (await harness.post("/auth/totp/skip")).status_code == 401

    async def test_pending_login_is_spent_after_skip(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await password_step(harness)
        name, token = pending_cookie(harness)
        pending_csrf = harness.csrf
        await harness.post("/auth/totp/skip")
        assert harness.client
        harness.client.cookies.set(name, token)
        harness.csrf = pending_csrf
        assert (await harness.post("/auth/totp/setup")).status_code == 401

    async def test_skip_ignores_a_body(self, harness: Harness) -> None:
        """Nothing in the request can talk the server into a skip; junk is simply unused."""
        rec = await harness.add_admin(totp=False, totp_required=True)
        await password_step(harness)
        r = await harness.post("/auth/totp/skip", json={"totp_required": False, "force": True})
        assert r.status_code == 403
        assert sessions_of(harness, rec.id) == 0


# ---- setting up two-factor later, from Your account ----


class TestSelfEnrol:
    async def test_signed_in_user_sets_up_two_factor(
        self, harness: Harness, another_client: Client
    ) -> None:
        rec = await harness.add_admin(totp=False)
        other = await another_client()
        await skip_in(other)
        await skip_in(harness)
        setup = await harness.post("/auth/totp/enrol")
        assert setup.status_code == 200
        secret = setup.json()["secret"]
        assert setup.json()["otpauth_uri"].startswith("otpauth://totp/")
        assert rec.totp_secret_sealed is None  # nothing stored until a code proves it
        r = await harness.post(
            "/auth/totp/enrol/confirm", json={"code": harness.fresh_code(secret)}
        )
        assert r.status_code == 200, r.text
        assert r.json()["admin"]["totp_enrolled"] is True
        assert rec.totp_secret_sealed is not None
        assert secret.encode() not in rec.totp_secret_sealed.replace(b"sealed:", b"")
        assert "admin.auth.totp_enrolled" in events(harness)
        # This session stays; the other one is signed out.
        assert (await harness.get("/auth/me")).status_code == 200
        assert (await other.get("/auth/me")).status_code == 401
        # From now on the code is asked for, and skipping is gone.
        harness.csrf = None
        assert (await password_step(harness)).json()["status"] == "totp_required"
        assert (await harness.post("/auth/totp/skip")).status_code == 403

    async def test_confirm_before_start_is_a_bad_request(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        r = await harness.post("/auth/totp/enrol/confirm", json={"code": "123456"})
        assert r.status_code == 400

    async def test_wrong_code_is_refused_and_audited(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await skip_in(harness)
        await harness.post("/auth/totp/enrol")
        r = await harness.post("/auth/totp/enrol/confirm", json={"code": "000000"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_code"
        assert rec.totp_secret_sealed is None
        assert events(harness)[-1] == "admin.auth.totp_failed"
        # A wrong code does not end the session.
        assert (await harness.get("/auth/me")).status_code == 200

    async def test_guessing_locks_the_account_like_the_login_code(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        await skip_in(harness)
        setup = await harness.post("/auth/totp/enrol")
        secret = setup.json()["secret"]
        for _ in range(harness.config.totp_max_failures):
            await harness.post("/auth/totp/enrol/confirm", json={"code": "000000"})
        locked = await harness.post("/auth/totp/enrol/confirm", json={"code": "000000"})
        assert locked.status_code == 429
        assert "admin.auth.totp_locked" in events(harness)
        # Even the right code waits for the lock; starting again is locked too.
        good = await harness.post(
            "/auth/totp/enrol/confirm", json={"code": harness.fresh_code(secret)}
        )
        assert good.status_code == 429
        assert (await harness.post("/auth/totp/enrol")).status_code == 429
        assert rec.totp_secret_sealed is None

    async def test_already_enrolled_conflicts(self, signed_in: Harness) -> None:
        assert (await signed_in.post("/auth/totp/enrol")).status_code == 409
        r = await signed_in.post("/auth/totp/enrol/confirm", json={"code": signed_in.fresh_code()})
        assert r.status_code == 409

    async def test_needs_csrf(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        assert (await harness.post("/auth/totp/enrol", csrf=False)).status_code == 403
        setup = await harness.post("/auth/totp/enrol")
        code = harness.fresh_code(setup.json()["secret"])
        r = await harness.post("/auth/totp/enrol/confirm", json={"code": code}, csrf=False)
        assert r.status_code == 403

    async def test_needs_a_session_not_a_pending_login(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await password_step(harness)
        assert (await harness.post("/auth/totp/enrol")).status_code == 401

    async def test_a_secret_started_in_one_session_is_not_usable_from_another(
        self, harness: Harness, another_client: Client
    ) -> None:
        rec = await harness.add_admin(totp=False)
        other = await another_client()
        await skip_in(other)
        await skip_in(harness)
        setup = await harness.post("/auth/totp/enrol")
        code = harness.fresh_code(setup.json()["secret"])
        r = await other.post("/auth/totp/enrol/confirm", json={"code": code})
        assert r.status_code == 400
        assert rec.totp_secret_sealed is None

    async def test_the_setup_expires(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        setup = await harness.post("/auth/totp/enrol")
        harness.clock.advance(harness.config.pending_ttl_s + 1)
        code = pyotp.TOTP(setup.json()["secret"]).at(harness.clock.now())
        assert (
            await harness.post("/auth/totp/enrol/confirm", json={"code": code})
        ).status_code == 400

    @pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 456", None, 123456])
    async def test_malformed_codes(self, harness: Harness, code: Any) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        await harness.post("/auth/totp/enrol")
        r = await harness.post("/auth/totp/enrol/confirm", json={"code": code})
        assert r.status_code == 422

    async def test_required_but_not_enrolled_can_enrol_from_the_account_page(
        self, harness: Harness
    ) -> None:
        """Required after they signed in: the old session can still finish setting it up."""
        rec = await harness.add_admin(totp=False)
        await skip_in(harness)
        await harness.directory.set_totp_required(rec.id, True)
        me = (await harness.get("/auth/me")).json()["admin"]
        assert me["totp_enforced"] is True and me["totp_enrolled"] is False
        setup = await harness.post("/auth/totp/enrol")
        code = harness.fresh_code(setup.json()["secret"])
        r = await harness.post("/auth/totp/enrol/confirm", json={"code": code})
        assert r.status_code == 200


# ---- turning it off again ----


class TestSelfDisable:
    async def test_turn_off_with_a_current_code(self, signed_in: Harness) -> None:
        rec = next(iter(signed_in.directory.rows.values()))
        r = await signed_in.post("/auth/totp/disable", json={"code": signed_in.fresh_code()})
        assert r.status_code == 200, r.text
        assert r.json()["admin"]["totp_enrolled"] is False
        assert rec.totp_secret_sealed is None
        assert events(signed_in)[-1] == "admin.auth.totp_disabled"
        assert (await signed_in.get("/auth/me")).status_code == 200
        signed_in.csrf = None
        assert (await password_step(signed_in)).json()["status"] == "totp_setup_offered"

    async def test_wrong_code_keeps_it_on(self, signed_in: Harness) -> None:
        rec = next(iter(signed_in.directory.rows.values()))
        r = await signed_in.post("/auth/totp/disable", json={"code": "000000"})
        assert r.status_code == 401
        assert rec.totp_secret_sealed is not None
        assert events(signed_in)[-1] == "admin.auth.totp_failed"

    async def test_the_code_used_to_sign_in_cannot_be_reused(self, harness: Harness) -> None:
        rec = await harness.add_admin()
        await password_step(harness)
        code = harness.fresh_code()
        r = await harness.post("/auth/totp/verify", json={"code": code})
        harness.csrf = r.json()["csrf_token"]
        again = await harness.post("/auth/totp/disable", json={"code": code})
        assert again.status_code == 401
        assert rec.totp_secret_sealed is not None

    async def test_per_user_requirement_refuses(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp_required=True)
        await harness.sign_in()
        r = await harness.post("/auth/totp/disable", json={"code": harness.fresh_code()})
        assert r.status_code == 403 and r.json()["error"]["code"] == "totp_required"
        assert rec.totp_secret_sealed is not None
        assert events(harness)[-1] == "admin.auth.totp_disable_refused"
        # Refused before the code was looked at, so it does not count as a wrong guess.
        assert (await harness.get("/auth/me")).status_code == 200

    async def test_install_wide_requirement_refuses(self, signed_in: Harness) -> None:
        require_for_everyone(signed_in)
        r = await signed_in.post("/auth/totp/disable", json={"code": signed_in.fresh_code()})
        assert r.status_code == 403
        assert next(iter(signed_in.directory.rows.values())).totp_secret_sealed is not None

    async def test_not_enrolled_conflicts(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        r = await harness.post("/auth/totp/disable", json={"code": "123456"})
        assert r.status_code == 409

    async def test_needs_csrf_and_a_session(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/auth/totp/disable", json={"code": signed_in.fresh_code()}, csrf=False
        )
        assert r.status_code == 403
        await signed_in.post("/auth/logout")
        r = await signed_in.post("/auth/totp/disable", json={"code": signed_in.fresh_code()})
        assert r.status_code == 401

    async def test_other_sessions_end(self, harness: Harness, another_client: Client) -> None:
        await harness.add_admin()
        other = await another_client()
        await other.sign_in()
        await harness.sign_in()
        r = await harness.post("/auth/totp/disable", json={"code": harness.fresh_code()})
        assert r.status_code == 200
        assert (await other.get("/auth/me")).status_code == 401
        assert (await harness.get("/auth/me")).status_code == 200


# ---- the per-user flag, managed on the Users page ----


class TestPerUserFlag:
    async def test_create_with_the_flag(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/admins",
            json={
                "email": SECOND,
                "password": PASSWORD,
                "role": "viewer",
                "totp_required": True,
            },
        )
        assert r.status_code == 201
        assert r.json()["totp_required"] is True and r.json()["totp_enforced"] is True
        event = signed_in.audit.events[-1]
        assert event["event"] == "admin.admin.create"
        assert event["details"]["two_factor_required"] is True
        other = copy.copy(signed_in)
        await other.open()
        try:
            assert (await password_step(other, SECOND)).json()["status"] == "totp_setup_required"
        finally:
            assert other.client
            await other.client.aclose()

    async def test_create_defaults_to_optional(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/admins",
            json={"email": SECOND, "password": "a-long-enough-password", "role": "viewer"},
        )
        assert r.json()["totp_required"] is False and r.json()["totp_enforced"] is False

    async def test_switching_it_on_signs_out_someone_without_two_factor(
        self, signed_in: Harness, another_client: Client
    ) -> None:
        rec = await signed_in.add_admin(SECOND, totp=False, role=AdminRole.VIEWER)
        other = await another_client()
        await skip_in(other, SECOND)
        r = await signed_in.patch(f"/admins/{rec.id}", json={"totp_required": True})
        assert r.status_code == 200
        assert r.json()["totp_required"] is True
        assert rec.totp_required is True
        assert (await other.get("/auth/me")).status_code == 401
        event = signed_in.audit.events[-1]
        assert event["event"] == "admin.admin.update"
        assert event["details"]["fields"] == ["totp_required"]
        assert event["details"]["two_factor_required"] is True

    async def test_switching_it_on_for_an_enrolled_user_keeps_their_session(
        self, signed_in: Harness, another_client: Client
    ) -> None:
        rec = await signed_in.add_admin(SECOND, role=AdminRole.VIEWER)
        other = await another_client()
        await other.sign_in(SECOND)
        await signed_in.patch(f"/admins/{rec.id}", json={"totp_required": True})
        assert (await other.get("/auth/me")).status_code == 200

    async def test_switching_it_off_keeps_sessions(
        self, signed_in: Harness, another_client: Client
    ) -> None:
        rec = await signed_in.add_admin(SECOND, role=AdminRole.VIEWER, totp_required=True)
        other = await another_client()
        await other.sign_in(SECOND)
        r = await signed_in.patch(f"/admins/{rec.id}", json={"totp_required": False})
        assert r.status_code == 200 and rec.totp_required is False
        assert (await other.get("/auth/me")).status_code == 200

    @pytest.mark.parametrize("value", [True, False])
    async def test_nobody_changes_it_for_themselves(self, signed_in: Harness, value: bool) -> None:
        me = next(iter(signed_in.directory.rows.values()))
        r = await signed_in.patch(f"/admins/{me.id}", json={"totp_required": value})
        assert r.status_code == 409
        assert me.totp_required is False

    async def test_same_reach_rules_as_access(
        self, harness: Harness, another_client: Client
    ) -> None:
        """A users:edit manager who is not an owner cannot touch an owner's flag."""
        owner = await harness.add_admin()
        await harness.add_admin(
            "manager@example.com", role=AdminRole.CUSTOM, permissions={"users": "edit"}
        )
        manager = await another_client()
        await manager.sign_in("manager@example.com")
        r = await manager.patch(f"/admins/{owner.id}", json={"totp_required": True})
        assert r.status_code == 403
        assert owner.totp_required is False

    async def test_users_view_cannot_change_it(
        self, harness: Harness, another_client: Client
    ) -> None:
        target = await harness.add_admin(SECOND, role=AdminRole.VIEWER)
        await harness.add_admin(
            "reader@example.com", role=AdminRole.CUSTOM, permissions={"users": "view"}
        )
        reader = await another_client()
        await reader.sign_in("reader@example.com")
        r = await reader.patch(f"/admins/{target.id}", json={"totp_required": True})
        assert r.status_code == 403
        assert target.totp_required is False

    @pytest.mark.parametrize("value", ["maybe", 2, [], {"on": True}])
    async def test_absurd_values_are_refused(self, signed_in: Harness, value: Any) -> None:
        rec = await signed_in.add_admin(SECOND, role=AdminRole.VIEWER)
        r = await signed_in.patch(f"/admins/{rec.id}", json={"totp_required": value})
        assert r.status_code == 422
        assert rec.totp_required is False

    async def test_list_and_me_show_both_flags(self, signed_in: Harness) -> None:
        await signed_in.add_admin(SECOND, role=AdminRole.VIEWER, totp=False, totp_required=True)
        users = {u["email"]: u for u in (await signed_in.get("/admins")).json()["items"]}
        assert users[SECOND]["totp_enrolled"] is False
        assert users[SECOND]["totp_required"] is True and users[SECOND]["totp_enforced"] is True
        assert users[EMAIL]["totp_required"] is False and users[EMAIL]["totp_enforced"] is False
        require_for_everyone(signed_in)
        users = {u["email"]: u for u in (await signed_in.get("/admins")).json()["items"]}
        assert users[EMAIL]["totp_required"] is False and users[EMAIL]["totp_enforced"] is True
        me = (await signed_in.get("/auth/me")).json()["admin"]
        assert me["totp_enrolled"] is True and me["totp_enforced"] is True

    async def test_reset_by_a_manager_still_works(self, signed_in: Harness) -> None:
        rec = await signed_in.add_admin(SECOND, role=AdminRole.VIEWER, totp_required=True)
        assert (await signed_in.post(f"/admins/{rec.id}/reset-totp")).status_code == 204
        assert rec.totp_secret_sealed is None and rec.totp_required is True


# ---- the install-wide switch on the Settings page ----


def settings_out(require_totp: bool) -> SettingsOut:
    return SettingsOut(
        gateway_policy=GatewayPolicy(),
        answer_mode="single_pass",
        test_spend_cap_usd=Decimal("1.00"),
        defaults=SettingsDefaults(),
        require_totp=require_totp,
        environment=EnvironmentInfo(
            chat_domain="chat.example.com",
            retention_days=30,
            turnstile_site_key="",
            turnstile_secret_set=False,
            master_key_set=True,
            cloudflare_access_enabled=False,
        ),
    )


class TestEveryoneSwitch:
    async def test_turning_it_on_signs_out_everyone_without_two_factor(
        self, signed_in: Harness, another_client: Client
    ) -> None:
        settings = signed_in.stubs["settings"]
        settings.patch.return_value = settings_out(True)
        lax = await signed_in.add_admin(SECOND, role=AdminRole.VIEWER, totp=False)
        strict = await signed_in.add_admin("strict@example.com", role=AdminRole.VIEWER)
        lax_client, strict_client = await another_client(), await another_client()
        await skip_in(lax_client, SECOND)
        await strict_client.sign_in("strict@example.com")
        r = await signed_in.patch("/settings", json={"require_totp": True})
        assert r.status_code == 200 and r.json()["require_totp"] is True
        assert settings.patch.await_args.args[0].require_totp is True
        assert sessions_of(signed_in, lax.id) == 0
        assert sessions_of(signed_in, strict.id) == 1
        assert (await signed_in.get("/auth/me")).status_code == 200
        event = signed_in.audit.events[-1]
        assert event["event"] == "admin.settings.update"
        assert event["details"]["two_factor_for_everyone"] is True
        assert event["details"]["signed_out_users"] == 1

    async def test_cannot_be_turned_on_by_someone_without_two_factor(
        self, harness: Harness
    ) -> None:
        await harness.add_admin(totp=False)
        await skip_in(harness)
        r = await harness.patch("/settings", json={"require_totp": True})
        assert r.status_code == 409
        harness.stubs["settings"].patch.assert_not_awaited()

    async def test_saving_it_again_signs_nobody_out(
        self, harness: Harness, another_client: Client
    ) -> None:
        """Already on: re-saving the form must not keep signing people out (or refuse)."""
        settings = harness.stubs["settings"]
        settings.patch.return_value = settings_out(True)
        await harness.add_admin(totp=False)
        await skip_in(harness)  # signed in before the switch went on
        require_for_everyone(harness)
        r = await harness.patch("/settings", json={"require_totp": True, "answer_mode": "two_pass"})
        assert r.status_code == 200
        assert "signed_out_users" not in harness.audit.events[-1]["details"]
        assert (await harness.get("/auth/me")).status_code == 200

    async def test_turning_it_off_is_audited_and_signs_nobody_out(self, signed_in: Harness) -> None:
        settings = signed_in.stubs["settings"]
        settings.patch.return_value = settings_out(False)
        require_for_everyone(signed_in)
        r = await signed_in.patch("/settings", json={"require_totp": False})
        assert r.status_code == 200
        details = signed_in.audit.events[-1]["details"]
        assert details["two_factor_for_everyone"] is False
        assert "signed_out_users" not in details

    async def test_other_settings_leave_it_alone(self, signed_in: Harness) -> None:
        settings = signed_in.stubs["settings"]
        settings.patch.return_value = settings_out(False)
        r = await signed_in.patch("/settings", json={"answer_mode": "two_pass"})
        assert r.status_code == 200
        assert settings.patch.await_args.args[0].require_totp is None
        assert "two_factor_for_everyone" not in signed_in.audit.events[-1]["details"]

    @pytest.mark.parametrize("value", ["yes please", 3, {}])
    async def test_absurd_values_are_refused(self, signed_in: Harness, value: Any) -> None:
        r = await signed_in.patch("/settings", json={"require_totp": value})
        assert r.status_code == 422
        signed_in.stubs["settings"].patch.assert_not_awaited()

    async def test_needs_settings_edit(self, harness: Harness, another_client: Client) -> None:
        await harness.add_admin()
        await harness.add_admin(
            "users@example.com", role=AdminRole.CUSTOM, permissions={"users": "edit"}
        )
        manager = await another_client()
        await manager.sign_in("users@example.com")
        r = await manager.patch("/settings", json={"require_totp": True})
        assert r.status_code == 403
        harness.stubs["settings"].patch.assert_not_awaited()
