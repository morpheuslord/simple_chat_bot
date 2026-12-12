"""Two-factor recovery codes, the per-account login throttle, the password-change
throttle and the 500 handler's logging. Time moves only through the fake clock."""

from __future__ import annotations

import logging
import re
from copy import copy
from uuid import uuid4

import pytest
from scb_api.admin.config import AdminConfig
from scb_api.admin.errors import RateLimited
from scb_api.admin.security.recovery import RecoveryCodes
from scb_api.admin.security.throttle import LoginThrottle
from scb_core.db.enums import AdminRole

from .conftest import EMAIL, PASSWORD, Harness
from .fakes import FakeClock, MemoryEphemeral, MemoryRecoveryCodes

SHAPE = re.compile(r"^[23456789a-hjkmnp-z]{4}-[23456789a-hjkmnp-z]{4}$")


async def password_step(h: Harness, password: str = PASSWORD) -> int:
    r = await h.post("/auth/login", json={"email": EMAIL, "password": password})
    if r.status_code == 200:
        h.csrf = r.json()["csrf_token"]
    return r.status_code


async def enrol_at_login(h: Harness) -> list[str]:
    """Sign in an admin without two-factor and set it up; returns the first codes."""
    await h.add_admin(totp=False)
    assert await password_step(h) == 200
    secret = (await h.post("/auth/totp/setup")).json()["secret"]
    h.totp_secret = secret
    r = await h.post("/auth/totp/verify", json={"code": h.fresh_code()})
    assert r.status_code == 200, r.text
    h.csrf = r.json()["csrf_token"]
    body = r.json()
    assert body["recovery_codes_left"] == 10
    codes: list[str] = body["recovery_codes"]
    return codes


class TestRecoveryCodes:
    async def test_first_enrolment_issues_ten_single_use_codes(self, harness: Harness) -> None:
        codes = await enrol_at_login(harness)
        assert len(codes) == 10 and len(set(codes)) == 10
        assert all(SHAPE.fullmatch(c) for c in codes)
        me = (await harness.get("/auth/me")).json()
        assert me["recovery_codes_left"] == 10 and me.get("recovery_codes") is None

        await harness.post("/auth/logout")
        assert await password_step(harness) == 200
        r = await harness.post("/auth/totp/verify", json={"code": codes[0].upper()})
        assert r.status_code == 200, r.text
        assert r.json()["recovery_codes_left"] == 9
        assert any(e["event"] == "admin.auth.recovery_code_used" for e in harness.audit.events)

        await harness.post("/auth/logout")
        assert await password_step(harness) == 200
        again = await harness.post("/auth/totp/verify", json={"code": codes[0]})
        assert again.status_code == 401  # each code works once

    async def test_wrong_recovery_codes_count_toward_the_lockout(self, harness: Harness) -> None:
        codes = await enrol_at_login(harness)
        await harness.post("/auth/logout")
        assert await password_step(harness) == 200
        for _ in range(5):
            r = await harness.post("/auth/totp/verify", json={"code": "zzzz-zzzz"})
            assert r.status_code == 401
        assert await password_step(harness) == 200  # a fresh pending login buys no guesses
        locked = await harness.post("/auth/totp/verify", json={"code": codes[1]})
        assert locked.status_code == 429
        admin_id = next(iter(harness.recovery_codes.rows))
        assert await harness.recovery_codes.count(admin_id) == 10  # the code was not spent

    async def test_new_set_needs_a_current_totp_code(self, harness: Harness) -> None:
        old = await enrol_at_login(harness)
        bad = await harness.post("/auth/totp/recovery-codes", json={"code": "000000"})
        assert bad.status_code == 401
        no_code = await harness.post("/auth/totp/recovery-codes", json={"code": old[0]})
        assert no_code.status_code == 422  # a recovery code cannot mint new codes
        r = await harness.post("/auth/totp/recovery-codes", json={"code": harness.fresh_code()})
        assert r.status_code == 200, r.text
        new = r.json()["codes"]
        assert len(new) == 10 and not set(new) & set(old)

        await harness.post("/auth/logout")
        assert await password_step(harness) == 200
        assert (await harness.post("/auth/totp/verify", json={"code": old[2]})).status_code == 401
        assert await password_step(harness) == 200
        assert (await harness.post("/auth/totp/verify", json={"code": new[0]})).status_code == 200

    async def test_owner_reset_of_two_factor_clears_the_codes(self, harness: Harness) -> None:
        await harness.add_admin("boss@example.com")
        target = await harness.add_admin(role=AdminRole.EDITOR)
        await harness.recovery_codes.replace(target.id, ["a" * 64, "b" * 64])
        boss = await sign_in_as(harness, "boss@example.com")
        r = await boss.post(f"/admins/{target.id}/reset-totp")
        assert r.status_code == 204, r.text
        assert await harness.recovery_codes.count(target.id) == 0

    async def test_turning_two_factor_off_clears_the_codes(self, harness: Harness) -> None:
        await enrol_at_login(harness)
        r = await harness.post("/auth/totp/disable", json={"code": harness.fresh_code()})
        assert r.status_code == 200, r.text
        assert r.json()["recovery_codes_left"] == 0
        assert all(not v for v in harness.recovery_codes.rows.values())


class TestRecoveryCodeHashing:
    async def test_hashes_are_keyed_and_bound_to_the_admin(self) -> None:
        store = MemoryRecoveryCodes()
        codes = RecoveryCodes(b"k" * 32, store)
        a, b = uuid4(), uuid4()
        issued = await codes.issue(a)
        stored = store.rows[a]
        assert not any(c.replace("-", "") in h for c in issued for h in stored)
        assert not await codes.use(b, issued[0])  # another account's code
        other_key = RecoveryCodes(b"x" * 32, store)
        assert not await other_key.use(a, issued[0])
        assert await codes.use(a, issued[0].replace("-", "").upper())
        assert await codes.left(a) == 9

    def test_shape(self) -> None:
        assert RecoveryCodes.looks_like("k7m2-9xqp") and not RecoveryCodes.looks_like("123456")
        with pytest.raises(ValueError):
            RecoveryCodes(b"short", MemoryRecoveryCodes())


def throttle(**overrides: int) -> tuple[LoginThrottle, FakeClock]:
    clock = FakeClock()
    config = AdminConfig(environment="test", csrf_key=b"k" * 32, **overrides)
    return LoginThrottle(config, MemoryEphemeral(clock)), clock


class TestLoginThrottle:
    async def test_account_budget_holds_across_addresses(self) -> None:
        t, clock = throttle(login_max_failures_per_account_any_ip=3)
        for i in range(3):
            await t.begin(f"10.0.0.{i}", EMAIL)
        with pytest.raises(RateLimited):
            await t.begin("10.9.9.9", EMAIL)  # a fresh address does not help
        await t.begin("10.9.9.9", "someone-else@example.com")
        clock.advance(901)
        await t.begin("10.9.9.9", EMAIL)

    async def test_counted_before_the_password_check(self) -> None:
        harness = Harness(
            login_max_failures_per_account_any_ip=2, login_max_failures_per_account=50
        )
        await harness.open()
        try:
            await harness.add_admin()
            assert await password_step(harness, "wrong-wrong") == 401
            assert await password_step(harness, "wrong-wrong") == 401
            assert await password_step(harness) == 429  # the right password is not even checked
        finally:
            await harness.close()

    async def test_success_gives_back_only_its_own_attempt(self) -> None:
        t, _ = throttle(login_max_failures_per_account_any_ip=2)
        await t.begin("1.1.1.1", EMAIL)
        await t.begin("2.2.2.2", EMAIL)
        await t.succeeded("2.2.2.2", EMAIL)
        await t.begin("2.2.2.2", EMAIL)  # back to 2: the stranger's guess still counts
        with pytest.raises(RateLimited):
            await t.begin("3.3.3.3", EMAIL)

    async def test_password_change_is_throttled(self, signed_in: Harness) -> None:
        body = {"current_password": "not-it-at-all", "new_password": "a brand new passphrase"}
        for _ in range(5):
            assert (await signed_in.post("/auth/password", json=body)).status_code == 401
        right = {"current_password": PASSWORD, "new_password": "a brand new passphrase"}
        assert (await signed_in.post("/auth/password", json=right)).status_code == 429
        signed_in.clock.advance(901)
        assert (await signed_in.post("/auth/password", json=right)).status_code == 204


async def test_unexpected_errors_log_traceback_with_request_id(
    signed_in: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    signed_in.stubs["settings"].get.side_effect = RuntimeError("secret detail")
    with caplog.at_level(logging.ERROR, logger="scb_api.admin.errors"):
        r = await signed_in.get("/settings")
    assert r.status_code == 500 and "secret detail" not in r.text
    rid = r.json()["request_id"]
    assert r.json()["error"]["message"] == "Something went wrong."
    record = next(rec for rec in caplog.records if rid in rec.getMessage())
    assert record.exc_info is not None and record.exc_info[0] is RuntimeError


async def sign_in_as(h: Harness, email: str) -> Harness:
    other = copy(h)
    await other.open()
    other.owns_media_dir = False
    await other.sign_in(email)
    return other
