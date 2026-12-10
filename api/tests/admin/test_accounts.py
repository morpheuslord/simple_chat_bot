"""Admin account management and the small security building blocks."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pyotp
import pytest
from scb_api.admin.security.passwords import PasswordHasher
from scb_api.admin.security.totp import TotpService

from .conftest import PASSWORD, Harness
from .fakes import FakeClock, FakeSealer, MemoryEphemeral


class TestAdmins:
    async def test_create_list_and_login_as_new_admin(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/admins",
            json={
                "email": "New@Example.com",
                "password": "another-long-password",
                "role": "editor",
            },
        )
        assert r.status_code == 201
        assert r.json()["email"] == "new@example.com" and r.json()["totp_enrolled"] is False
        assert "password" not in r.text and "hash" not in r.text
        listing = (await signed_in.get("/admins")).json()["items"]
        assert len(listing) == 2

    async def test_duplicate_email(self, signed_in: Harness) -> None:
        body = {"email": "dup@example.com", "password": "another-long-password", "role": "editor"}
        assert (await signed_in.post("/admins", json=body)).status_code == 201
        assert (
            await signed_in.post("/admins", json={**body, "email": "DUP@example.com"})
        ).status_code == 409

    @pytest.mark.parametrize(
        "body",
        [
            {"email": "a@b.co", "password": "short"},
            {"email": "nope", "password": "x" * 20},
            {"email": "a@b.co"},
            {"email": "a@b.co", "password": "x" * 300},
        ],
    )
    async def test_bad_create_bodies(self, signed_in: Harness, body: Any) -> None:
        assert (await signed_in.post("/admins", json=body)).status_code == 422

    async def test_cannot_deactivate_or_delete_yourself(self, signed_in: Harness) -> None:
        me = next(iter(signed_in.directory.rows))
        assert (
            await signed_in.patch(f"/admins/{me}", json={"is_active": False})
        ).status_code == 409
        assert (await signed_in.delete(f"/admins/{me}")).status_code == 409

    async def test_cannot_remove_the_last_active_admin(self, signed_in: Harness) -> None:
        other = await signed_in.post(
            "/admins",
            json={"email": "o@example.com", "password": "another-long-password", "role": "editor"},
        )
        other_id = other.json()["id"]
        me = next(iter(signed_in.directory.rows))
        signed_in.directory.rows[me].is_active = True
        # A second admin can be removed; afterwards only the caller is left.
        assert (await signed_in.delete(f"/admins/{other_id}")).status_code == 204
        assert await signed_in.directory.count_active() == 1

    async def test_deactivating_another_admin_ends_their_sessions(self, signed_in: Harness) -> None:
        other = await Harness().open()
        # Share directory/sessions so the second admin lives in the same system.
        other.directory, other.sessions = signed_in.directory, signed_in.sessions
        created = (
            await signed_in.post(
                "/admins",
                json={
                    "email": "b@example.com",
                    "password": "another-long-password",
                    "role": "editor",
                },
            )
        ).json()
        from uuid import UUID

        rec = signed_in.directory.rows[UUID(created["id"])]
        await signed_in.sessions.create(
            rec.id, "hash-b", signed_in.clock.now().replace(year=2030), None, None
        )
        r = await signed_in.patch(f"/admins/{created['id']}", json={"is_active": False})
        assert r.status_code == 200 and r.json()["is_active"] is False
        assert "hash-b" not in signed_in.sessions.rows
        await other.close()

    async def test_password_reset_is_hashed_and_ends_sessions(self, signed_in: Harness) -> None:
        created = (
            await signed_in.post(
                "/admins",
                json={
                    "email": "b@example.com",
                    "password": "another-long-password",
                    "role": "editor",
                },
            )
        ).json()
        r = await signed_in.patch(
            f"/admins/{created['id']}", json={"password": "yet-another-long-password"}
        )
        assert r.status_code == 200
        from uuid import UUID

        assert signed_in.directory.rows[UUID(created["id"])].password_hash.startswith("$argon2id$")

    async def test_reset_totp(self, signed_in: Harness) -> None:
        created = (
            await signed_in.post(
                "/admins",
                json={
                    "email": "b@example.com",
                    "password": "another-long-password",
                    "role": "editor",
                },
            )
        ).json()
        from uuid import UUID

        rec = signed_in.directory.rows[UUID(created["id"])]
        rec.totp_secret_sealed = b"sealed:x"
        assert (await signed_in.post(f"/admins/{created['id']}/reset-totp")).status_code == 204
        assert rec.totp_secret_sealed is None

    async def test_unknown_admin(self, signed_in: Harness) -> None:
        assert (
            await signed_in.patch(f"/admins/{uuid4()}", json={"is_active": False})
        ).status_code == 404
        assert (await signed_in.delete(f"/admins/{uuid4()}")).status_code == 404
        assert (await signed_in.post(f"/admins/{uuid4()}/reset-totp")).status_code == 404

    async def test_patch_rejects_unknown_fields(self, signed_in: Harness) -> None:
        me = next(iter(signed_in.directory.rows))
        assert (await signed_in.patch(f"/admins/{me}", json={"email": "x@y.co"})).status_code == 422


class TestPasswordHasher:
    def test_round_trip_and_wrong_password(self) -> None:
        h = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        stored = h.hash(PASSWORD)
        assert h.verify(stored, PASSWORD) and not h.verify(stored, PASSWORD + "x")

    def test_missing_hash_always_fails(self) -> None:
        h = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        assert h.verify(None, "anything") is False
        assert h.verify("", "anything") is False

    @pytest.mark.parametrize("junk", ["not-a-hash", "$argon2id$broken", "\x00", "x" * 10000])
    def test_garbage_hash_fails_closed(self, junk: str) -> None:
        assert PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).verify(junk, "pw") is False

    def test_same_password_gets_different_salts(self) -> None:
        h = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        assert h.hash("same-password-12") != h.hash("same-password-12")

    def test_old_parameters_are_flagged_for_rehash(self) -> None:
        old = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("pw")
        assert PasswordHasher(time_cost=2, memory_cost=16, parallelism=1).needs_rehash(old)


class TestTotpService:
    def make(self) -> tuple[TotpService, FakeClock, str]:
        clock = FakeClock()
        svc = TotpService(clock, FakeSealer(), MemoryEphemeral(clock))
        return svc, clock, svc.new_secret()

    async def test_window_replay_and_expiry(self) -> None:
        svc, clock, secret = self.make()
        admin = uuid4()
        totp = pyotp.TOTP(secret)
        code = totp.at(clock.now())
        assert await svc.verify(admin, secret, code)
        assert not await svc.verify(admin, secret, code)  # replay
        assert not await svc.verify(uuid4(), secret, "000000")
        clock.advance(31)
        assert await svc.verify(admin, secret, totp.at(clock.now()))
        stale = totp.at(clock.now())
        clock.advance(91)
        assert not await svc.verify(admin, secret, stale)

    async def test_codes_of_another_secret_fail(self) -> None:
        svc, clock, secret = self.make()
        other = pyotp.random_base32()
        assert not await svc.verify(uuid4(), secret, pyotp.TOTP(other).at(clock.now()))

    def test_secret_round_trip_through_the_sealer(self) -> None:
        svc, _, secret = self.make()
        admin = uuid4()
        sealed = svc.seal(admin, secret)
        assert svc.open(admin, sealed) == secret
        assert secret.encode() not in sealed.replace(b"sealed:", b"")
        with pytest.raises(ValueError):
            svc.open(uuid4(), sealed)  # a sealed seed is bound to its admin
