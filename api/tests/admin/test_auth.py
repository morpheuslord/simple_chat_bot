"""Login, TOTP, sessions, CSRF and cookie behaviour."""

from __future__ import annotations

from typing import Any

import httpx
import pyotp
import pytest
from scb_api.admin.auth_service import AdminBootstrapper

from .conftest import EMAIL, PASSWORD, Harness


def strip_id(resp: httpx.Response) -> dict[str, Any]:
    body: dict[str, Any] = resp.json()
    body.pop("request_id", None)
    return body


class TestLogin:
    async def test_wrong_password_and_unknown_email_look_the_same(self, harness: Harness) -> None:
        await harness.add_admin()
        wrong = await harness.post(
            "/auth/login", json={"email": EMAIL, "password": "nope-nope-nope"}
        )
        unknown = await harness.post(
            "/auth/login", json={"email": "who@example.com", "password": "nope-nope-nope"}
        )
        assert wrong.status_code == unknown.status_code == 401
        assert strip_id(wrong) == strip_id(unknown)
        assert wrong.json()["error"]["code"] == "invalid_credentials"
        assert "set-cookie" not in wrong.headers and "set-cookie" not in unknown.headers

    async def test_disabled_admin_gets_the_same_answer(self, harness: Harness) -> None:
        rec = await harness.add_admin()
        rec.is_active = False
        r = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_credentials"

    async def test_email_is_case_insensitive(self, harness: Harness) -> None:
        await harness.add_admin()
        r = await harness.post("/auth/login", json={"email": EMAIL.upper(), "password": PASSWORD})
        assert r.status_code == 200

    @pytest.mark.parametrize(
        "body",
        [
            {},
            {"email": EMAIL},
            {"email": "not-an-email", "password": "x"},
            {"email": EMAIL, "password": ""},
            {"email": EMAIL, "password": "x" * 300},
            {"email": EMAIL, "password": "x", "extra": 1},
            {"email": ["a"], "password": "x"},
            {"email": None, "password": None},
        ],
    )
    async def test_bad_bodies_are_rejected(self, harness: Harness, body: Any) -> None:
        r = await harness.post("/auth/login", json=body)
        assert r.status_code == 422

    async def test_login_cookies_have_safe_flags(self, harness: Harness) -> None:
        await harness.add_admin()
        r = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        cookies = {c.split("=")[0]: c.lower() for c in r.headers.get_list("set-cookie")}
        pending = cookies["__Host-scb_pending"]
        assert "httponly" in pending and "secure" in pending
        assert "samesite=strict" in pending and "path=/" in pending and "domain" not in pending
        csrf = cookies["__Host-scb_csrf"]
        assert "httponly" not in csrf and "secure" in csrf and "samesite=strict" in csrf
        body = r.json()
        assert body["status"] == "totp_required" and body["insecure_transport"] is False

    async def test_rate_limit_per_account_then_recovers(self, harness: Harness) -> None:
        await harness.add_admin()
        for _ in range(5):
            r = await harness.post(
                "/auth/login", json={"email": EMAIL, "password": "wrong-wrong-wrong"}
            )
            assert r.status_code == 401
        blocked = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limited"
        assert int(blocked.headers["retry-after"]) > 0
        harness.clock.advance(901)
        ok = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert ok.status_code == 200

    async def test_rate_limit_per_ip_across_many_emails(self, harness: Harness) -> None:
        for i in range(20):
            r = await harness.post(
                "/auth/login", json={"email": f"u{i}@example.com", "password": "pw"}
            )
            assert r.status_code == 401
        r = await harness.post(
            "/auth/login", json={"email": "another@example.com", "password": "pw"}
        )
        assert r.status_code == 429

    async def test_success_clears_the_account_counter(self, harness: Harness) -> None:
        await harness.add_admin()
        for _ in range(4):
            await harness.post(
                "/auth/login", json={"email": EMAIL, "password": "wrong-wrong-wrong"}
            )
        assert (
            await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        ).status_code == 200
        for _ in range(4):
            r = await harness.post(
                "/auth/login", json={"email": EMAIL, "password": "wrong-wrong-wrong"}
            )
            assert r.status_code == 401

    async def test_passwords_are_stored_as_argon2(self, harness: Harness) -> None:
        rec = await harness.add_admin()
        assert rec.password_hash.startswith("$argon2id$")
        assert PASSWORD not in rec.password_hash


class TestTotp:
    async def login(self, h: Harness) -> None:
        r = await h.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        h.csrf = r.json()["csrf_token"]

    async def test_full_login_gives_a_session(self, harness: Harness) -> None:
        await harness.add_admin()
        r = await harness.sign_in()
        assert r.json()["admin"]["email"] == EMAIL
        me = await harness.get("/auth/me")
        assert me.status_code == 200 and me.json()["csrf_token"] == harness.csrf

    async def test_session_cookie_flags(self, harness: Harness) -> None:
        await harness.add_admin()
        r = await harness.sign_in()
        cookies = {c.split("=")[0]: c.lower() for c in r.headers.get_list("set-cookie")}
        session = cookies["__Host-scb_session"]
        assert "httponly" in session and "secure" in session and "samesite=strict" in session
        assert "max-age=43200" in session
        assert "domain" not in session

    async def test_wrong_code(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        r = await harness.post("/auth/totp/verify", json={"code": "000000"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_code"
        assert (await harness.get("/auth/me")).status_code == 401

    @pytest.mark.parametrize(
        "code", ["", "12345", "1234567", "abcdef", "12 456", " 123456", "１２３４５６"]
    )
    async def test_malformed_code(self, harness: Harness, code: str) -> None:
        await harness.add_admin()
        await self.login(harness)
        r = await harness.post("/auth/totp/verify", json={"code": code})
        assert r.status_code == 422

    async def test_replayed_code_is_refused(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        code = harness.fresh_code()
        assert (await harness.post("/auth/totp/verify", json={"code": code})).status_code == 200
        await harness.post("/auth/logout")
        await self.login(harness)
        again = await harness.post("/auth/totp/verify", json={"code": code})
        assert again.status_code == 401

    async def test_expired_code_is_refused(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        old = pyotp.TOTP(harness.totp_secret).at(harness.clock.now())
        harness.clock.advance(120)
        r = await harness.post("/auth/totp/verify", json={"code": old})
        assert r.status_code == 401

    async def test_code_one_step_early_is_allowed(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        previous = pyotp.TOTP(harness.totp_secret).at(harness.clock.now().timestamp() - 30)
        assert (await harness.post("/auth/totp/verify", json={"code": previous})).status_code == 200

    async def test_five_wrong_codes_burn_the_pending_login(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        for _ in range(5):
            await harness.post("/auth/totp/verify", json={"code": "000000"})
        r = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code()})
        assert r.status_code == 401
        r = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code()})
        assert r.status_code == 401  # pending login is gone

    async def test_pending_login_expires(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        harness.clock.advance(301)
        r = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code()})
        assert r.status_code == 401

    async def test_verify_without_login_is_unauthenticated(self, harness: Harness) -> None:
        r = await harness.post("/auth/totp/verify", json={"code": "123456"}, csrf=False)
        assert r.status_code == 401

    async def test_enrolment_flow(self, harness: Harness) -> None:
        rec = await harness.add_admin(totp=False)
        r = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.json()["status"] == "totp_setup_required"
        harness.csrf = r.json()["csrf_token"]
        setup = await harness.post("/auth/totp/setup")
        assert setup.status_code == 200
        secret = setup.json()["secret"]
        assert setup.json()["otpauth_uri"].startswith("otpauth://totp/")
        assert rec.totp_secret_sealed is None  # nothing stored until proven
        bad = await harness.post("/auth/totp/verify", json={"code": "000000"})
        assert bad.status_code == 401
        good = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code(secret)})
        assert good.status_code == 200
        assert rec.totp_secret_sealed is not None
        assert secret.encode() not in rec.totp_secret_sealed.replace(
            b"sealed:", b""
        )  # sealed, not plain

    async def test_verify_before_setup_is_a_bad_request(self, harness: Harness) -> None:
        await harness.add_admin(totp=False)
        r = await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        harness.csrf = r.json()["csrf_token"]
        r = await harness.post("/auth/totp/verify", json={"code": "123456"})
        assert r.status_code == 400

    async def test_setup_when_already_enrolled_conflicts(self, harness: Harness) -> None:
        await harness.add_admin()
        await self.login(harness)
        assert (await harness.post("/auth/totp/setup")).status_code == 409


class TestSession:
    async def test_session_expires_after_twelve_hours(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/auth/me")).status_code == 200
        signed_in.clock.advance(12 * 3600 + 1)
        r = await signed_in.get("/auth/me")
        assert r.status_code == 401 and r.json()["error"]["code"] == "session_expired"

    async def test_logout_kills_the_session(self, signed_in: Harness) -> None:
        assert (await signed_in.post("/auth/logout")).status_code == 204
        assert (await signed_in.get("/auth/me")).status_code == 401
        assert not signed_in.sessions.rows

    async def test_tokens_are_stored_hashed(self, signed_in: Harness) -> None:
        token = signed_in.client.cookies["__Host-scb_session"]  # type: ignore[union-attr]
        assert token not in signed_in.sessions.rows
        assert len(signed_in.sessions.rows) == 1

    async def test_garbage_session_cookie(self, harness: Harness) -> None:
        assert harness.client
        harness.client.cookies.set("__Host-scb_session", "x" * 5000)
        assert (await harness.get("/auth/me")).status_code == 401

    async def test_deactivated_admin_loses_the_session(self, signed_in: Harness) -> None:
        next(iter(signed_in.directory.rows.values())).is_active = False
        assert (await signed_in.get("/auth/me")).status_code == 401

    async def test_change_password(self, signed_in: Harness) -> None:
        bad = await signed_in.post(
            "/auth/password",
            json={"current_password": "wrong", "new_password": "a-brand-new-password"},
        )
        assert bad.status_code == 401
        short = await signed_in.post(
            "/auth/password", json={"current_password": PASSWORD, "new_password": "short"}
        )
        assert short.status_code == 422
        ok = await signed_in.post(
            "/auth/password",
            json={"current_password": PASSWORD, "new_password": "a-brand-new-password"},
        )
        assert ok.status_code == 204
        assert (await signed_in.get("/auth/me")).status_code == 200  # this session survives


class TestCsrf:
    async def test_missing_header(self, signed_in: Harness) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, csrf=False)
        assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"

    async def test_wrong_header(self, signed_in: Harness) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, headers={"X-CSRF-Token": "nope"})
        assert r.status_code == 403

    async def test_header_and_cookie_equal_but_forged(self, signed_in: Harness) -> None:
        assert signed_in.client
        signed_in.client.cookies.set("__Host-scb_csrf", "forged-value")
        r = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"X-CSRF-Token": "forged-value"}
        )
        assert r.status_code == 403

    async def test_csrf_token_from_another_session_is_refused(self, signed_in: Harness) -> None:
        other = await Harness().open()
        await other.add_admin()
        await other.sign_in()
        r = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"X-CSRF-Token": other.csrf or ""}
        )
        assert r.status_code == 403
        await other.close()

    async def test_matching_token_passes(self, signed_in: Harness) -> None:
        r = await signed_in.post("/bots", json={"name": "x"})
        assert r.status_code == 201

    async def test_safe_methods_need_no_token(self, signed_in: Harness) -> None:
        assert (await signed_in.get("/bots", csrf=False)).status_code == 200

    async def test_foreign_origin_is_refused(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"Origin": "https://evil.test"}
        )
        assert r.status_code == 403

    async def test_same_origin_header_passes(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"Origin": "https://admin.test"}
        )
        assert r.status_code == 201

    @pytest.mark.parametrize(
        "origin",
        [
            "https://evil.test",
            "https://admin.test.evil.test",
            "https://evil.test:443",
            "https://admin.test:8443",
            "https://admin.test:99999",
            "https://admin.test@evil.test",
            "https://evil.test/admin.test",
            "ftp://admin.test",
            "admin.test",
            "garbage",
            "",
            "https://",
            "https://[::1",
            "nul",
        ],
    )
    async def test_any_other_origin_is_refused_even_with_a_valid_token(
        self, signed_in: Harness, origin: str
    ) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, headers={"Origin": origin})
        assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"

    @pytest.mark.parametrize(
        "origin", ["https://admin.test:443", "HTTPS://ADMIN.TEST", " https://admin.test "]
    )
    async def test_equivalent_spellings_of_the_same_origin_pass(
        self, signed_in: Harness, origin: str
    ) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, headers={"Origin": origin})
        assert r.status_code == 201

    @pytest.mark.parametrize("origin", ["null", "NULL", " null "])
    async def test_null_origin_falls_back_to_the_token(
        self, signed_in: Harness, origin: str
    ) -> None:
        ok = await signed_in.post("/bots", json={"name": "x"}, headers={"Origin": origin})
        assert ok.status_code == 201
        no_token = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"Origin": origin}, csrf=False
        )
        assert no_token.status_code == 403
        forged = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"Origin": origin, "X-CSRF-Token": "forged"}
        )
        assert forged.status_code == 403

    async def test_missing_origin_and_missing_token_is_refused(self, signed_in: Harness) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, csrf=False)
        assert "origin" not in {k.lower() for k in r.request.headers}
        assert r.status_code == 403

    @pytest.mark.parametrize("site", ["cross-site", "same-site", "CROSS-SITE", "bogus", ""])
    async def test_fetch_metadata_from_another_site_is_refused(
        self, signed_in: Harness, site: str
    ) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, headers={"Sec-Fetch-Site": site})
        assert r.status_code == 403

    @pytest.mark.parametrize("site", ["same-origin", "none"])
    async def test_fetch_metadata_from_this_origin_passes(
        self, signed_in: Harness, site: str
    ) -> None:
        r = await signed_in.post("/bots", json={"name": "x"}, headers={"Sec-Fetch-Site": site})
        assert r.status_code == 201

    @pytest.mark.parametrize(
        "base",
        ["http://192.168.1.20:8090", "http://dashboard.lan:8090", "http://[fd00::20]:8090"],
    )
    async def test_dashboard_on_a_port_can_sign_in_and_write(self, base: str) -> None:
        """The full browser flow behind nginx: Host and Origin both carry the port."""
        h = await Harness().open(base)
        try:
            await h.add_admin()
            same = {"Origin": base, "Sec-Fetch-Site": "same-origin"}
            r = await h.post(
                "/auth/login", json={"email": EMAIL, "password": PASSWORD}, headers=same
            )
            h.csrf = r.json()["csrf_token"]
            r = await h.post("/auth/totp/verify", json={"code": h.fresh_code()}, headers=same)
            assert r.status_code == 200, r.text
            h.csrf = r.json()["csrf_token"]
            assert (await h.post("/bots", json={"name": "x"}, headers=same)).status_code == 201
        finally:
            await h.close()

    @pytest.mark.parametrize(
        ("host", "origin"),
        [
            ("127.0.0.1", "http://127.0.0.1:8090"),  # what nginx used to send: port dropped
            ("127.0.0.1:8090", "http://127.0.0.1"),
            ("127.0.0.1:8090", "http://127.0.0.1:9999"),
            ("127.0.0.1:8090", "http://127.0.0.2:8090"),
        ],
    )
    async def test_port_must_match_too(self, signed_in: Harness, host: str, origin: str) -> None:
        r = await signed_in.post(
            "/bots", json={"name": "x"}, headers={"Host": host, "Origin": origin}
        )
        assert r.status_code == 403

    async def test_forwarded_host_is_accepted(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/bots",
            json={"name": "x"},
            headers={
                "Origin": "https://admin.test:8090",
                "X-Forwarded-Host": "admin.test:8090",
            },
        )
        assert r.status_code == 201

    async def test_pending_stage_requires_csrf_too(self, harness: Harness) -> None:
        await harness.add_admin()
        await harness.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        r = await harness.post("/auth/totp/verify", json={"code": harness.fresh_code()}, csrf=False)
        assert r.status_code == 403


class TestTransport:
    async def test_plain_http_on_a_lan_address_uses_plain_cookies(self) -> None:
        h = await Harness().open("http://192.168.1.20:8090")
        await h.add_admin()
        r = await h.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.json()["insecure_transport"] is True
        flags = {c.split("=")[0]: c.lower() for c in r.headers.get_list("set-cookie")}
        assert set(flags) == {"scb_pending", "scb_csrf"}
        assert "secure" not in flags["scb_pending"] and "httponly" in flags["scb_pending"]
        assert "samesite=strict" in flags["scb_pending"]
        h.csrf = r.json()["csrf_token"]
        done = await h.post("/auth/totp/verify", json={"code": h.fresh_code()})
        assert done.status_code == 200 and done.json()["insecure_transport"] is True
        assert (await h.get("/auth/me")).status_code == 200
        await h.close()

    @pytest.mark.parametrize("url", ["http://localhost:8090", "http://127.0.0.1:8090"])
    async def test_localhost_counts_as_secure(self, url: str) -> None:
        h = await Harness().open(url)
        await h.add_admin()
        r = await h.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert r.json()["insecure_transport"] is False
        assert any(c.startswith("__Host-scb_pending") for c in r.headers.get_list("set-cookie"))
        await h.close()

    async def test_forwarded_proto_https_counts_as_secure(self) -> None:
        h = await Harness().open("http://admin.internal")
        await h.add_admin()
        r = await h.post(
            "/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert r.json()["insecure_transport"] is False
        await h.close()


class TestBootstrap:
    async def test_creates_first_admin_once(self) -> None:
        h = await Harness(
            bootstrap_email="First@Example.com", bootstrap_password="a-long-bootstrap-pw"
        ).open()
        boot = AdminBootstrapper(h.config, h.directory, h.hasher)
        assert await boot.ensure_first_admin() is True
        assert await boot.ensure_first_admin() is False
        (rec,) = h.directory.rows.values()
        assert rec.email == "first@example.com" and rec.totp_secret_sealed is None
        assert "a-long-bootstrap-pw" not in rec.password_hash
        r = await h.post(
            "/auth/login", json={"email": "first@example.com", "password": "a-long-bootstrap-pw"}
        )
        assert r.json()["status"] == "totp_setup_required"
        await h.close()

    async def test_does_nothing_when_admins_exist_or_env_missing(self, harness: Harness) -> None:
        await harness.add_admin()
        boot = AdminBootstrapper(harness.config, harness.directory, harness.hasher)
        assert await boot.ensure_first_admin() is False

    async def test_lifespan_runs_bootstrap(self) -> None:
        h = await Harness(bootstrap_email="a@b.co", bootstrap_password="a-long-bootstrap-pw").open()
        async with h.app.router.lifespan_context(h.app):
            assert await h.directory.count() == 1
        await h.close()
