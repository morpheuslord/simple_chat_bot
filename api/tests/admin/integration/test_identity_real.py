"""Accounts, sessions, throttling and audit on real Postgres and Redis."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

import pytest
from scb_api.admin.errors import Conflict
from scb_api.admin.runtime import AdminRuntime
from scb_api.admin.services.identity import AdminIpHasher, SqlAuditSink
from scb_core.abuse import IdentityResolver
from scb_core.crypto import DecryptionError
from scb_core.db.models import Admin, AdminSession, RequestRecord
from scb_core.redis_store import RedisStore
from sqlalchemy import select

from .conftest import RealHarness

EMAIL = "owner@example.com"
PASSWORD = "correct horse battery staple"


async def test_full_login_and_session_in_the_database(real: RealHarness) -> None:
    await real.add_admin()
    await real.sign_in()
    assert (await real.get("/auth/me")).json()["admin"]["email"] == EMAIL
    async with real.database.session() as s:
        sessions = list(await s.scalars(select(AdminSession)))
    assert len(sessions) == 1
    assert real.client is not None
    token = real.client.cookies["__Host-scb_session"]
    assert token not in sessions[0].token_hash and len(sessions[0].token_hash) == 64
    assert (await real.post("/auth/logout")).status_code == 204
    async with real.database.session() as s:
        assert not list(await s.scalars(select(AdminSession)))


async def test_totp_seed_is_sealed_and_bound_to_its_admin(real: RealHarness) -> None:
    rec = await real.add_admin(totp=False)
    r = await real.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    real.csrf = r.json()["csrf_token"]
    secret = (await real.post("/auth/totp/setup")).json()["secret"]
    ok = await real.post("/auth/totp/verify", json={"code": real.fresh_code(secret)})
    assert ok.status_code == 200
    async with real.database.session() as s:
        admin_row = await s.get(Admin, rec.id)
    assert admin_row is not None
    stored = admin_row.totp_secret
    assert stored and secret.encode() not in stored
    assert real.sealer.open(stored, b"admins.totp:" + str(rec.id).encode()).decode() == secret
    with pytest.raises(DecryptionError):
        real.sealer.open(stored, b"admins.totp:" + str(uuid4()).encode())
    with pytest.raises(DecryptionError):
        real.sealer.open(stored)


async def test_a_sealed_seed_copied_to_another_admin_does_not_work(real: RealHarness) -> None:
    a = await real.add_admin()
    b = await real.directory.create("other@example.com", real.hasher.hash(PASSWORD))
    async with real.database.session() as s:
        admin_row = await s.get(Admin, a.id)
    assert admin_row is not None
    seed = admin_row.totp_secret
    await real.directory.set_totp_secret(b.id, seed)
    r = await real.post("/auth/login", json={"email": "other@example.com", "password": PASSWORD})
    real.csrf = r.json()["csrf_token"]
    resp = await real.post("/auth/totp/verify", json={"code": real.fresh_code()})
    assert resp.status_code == 500  # sealed to a different row; never accepted


async def test_login_throttle_lives_in_redis(real: RealHarness, redis_store: RedisStore) -> None:
    await real.add_admin()
    for _ in range(5):
        await real.post("/auth/login", json={"email": EMAIL, "password": "wrong-wrong-wrong"})
    r = await real.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    keys = await redis_store.client.keys("scb:admin:login-fail:*")
    assert keys
    assert not any(EMAIL in k for k in keys)  # emails are hashed, never stored


async def test_pending_login_and_replay_marks_expire_in_redis(
    real: RealHarness, redis_store: RedisStore
) -> None:
    await real.add_admin()
    await real.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    (key,) = await redis_store.client.keys("scb:admin:pending:*")
    assert 0 < await redis_store.client.ttl(key) <= 300


async def test_directory_rules(real: RealHarness) -> None:
    await real.add_admin()
    with pytest.raises(Conflict):
        await real.directory.create(EMAIL, "hash")
    assert await real.directory.count() == 1 and await real.directory.count_active() == 1


async def test_admin_management_end_to_end(admin: RealHarness) -> None:
    r = await admin.post(
        "/admins", json={"email": "two@example.com", "password": "another-long-password"}
    )
    assert r.status_code == 201
    other = r.json()["id"]
    assert (
        await admin.post(
            "/admins", json={"email": "TWO@example.com", "password": "another-long-password"}
        )
    ).status_code == 409
    assert len((await admin.get("/admins")).json()["items"]) == 2
    assert (await admin.patch(f"/admins/{other}", json={"is_active": False})).json()[
        "is_active"
    ] is False
    assert (await admin.delete(f"/admins/{other}")).status_code == 204
    me = (await admin.get("/auth/me")).json()["admin"]["id"]
    assert (await admin.delete(f"/admins/{me}")).status_code == 409


async def test_audit_rows_are_security_requests_without_secrets(admin: RealHarness) -> None:
    await admin.post("/bots", json={"name": "Audited"})
    await admin.post(
        "/providers",
        json={"name": "p", "kind": "openai", "credentials": {"api_key": "sk-HIDDEN-KEY-123"}},
    )
    async with admin.database.session() as s:
        rows = list(await s.scalars(select(RequestRecord).order_by(RequestRecord.id)))
    events = [r.event for r in rows]
    assert events == ["admin.auth.login", "admin.bot.create", "admin.provider.create"]
    assert all(
        r.kind.value == "security" and r.outcome == "ok" and r.score_delta == 0 for r in rows
    )
    assert "sk-HIDDEN-KEY-123" not in str([r.details for r in rows])
    assert all(len(r.ip_hash) == 32 for r in rows)
    assert rows[1].details["admin_id"] and rows[1].bot_id is not None


async def test_failed_logins_are_audited_without_the_email(real: RealHarness) -> None:
    await real.add_admin()
    await real.post("/auth/login", json={"email": EMAIL, "password": "wrong-wrong-wrong"})
    async with real.database.session() as s:
        (row,) = list(await s.scalars(select(RequestRecord)))
    assert row.event == "admin.auth.login_failed" and EMAIL not in str(row.details)


async def test_the_audit_sink_refuses_names_that_do_not_fit(real: RealHarness) -> None:
    sink = SqlAuditSink(
        real.database,
        AdminIpHasher(IdentityResolver(real.runtime._keys.derive(AdminRuntime.IP_HASH_LABEL))),
    )
    with pytest.raises(ValueError):
        await sink.write(event="admin." + "x" * 40, admin_id=None, ip=None, bot_id=None, details={})
    await sink.write(
        event="admin.ok", admin_id=None, ip="2001:db8::1", bot_id=None, details={"a": 1}
    )


def test_every_audit_event_name_fits_the_column() -> None:
    root = Path(__file__).parents[3] / "src" / "scb_api" / "admin"
    names = set()
    for path in root.rglob("*.py"):
        names |= set(re.findall(r'record\(\s*request,\s*"([a-z_.]+)"', path.read_text()))
    assert len(names) > 40
    assert all(len("admin." + n) <= SqlAuditSink.MAX_EVENT for n in names), sorted(
        n for n in names if len("admin." + n) > SqlAuditSink.MAX_EVENT
    )


async def test_ip_hash_matches_the_gateways(real: RealHarness) -> None:
    resolver = IdentityResolver(real.runtime._keys.derive(AdminRuntime.IP_HASH_LABEL))
    hasher = AdminIpHasher(resolver)
    visitor = resolver.resolve(["1.2.3.4"])
    assert hasher.hash("1.2.3.4") == visitor.ip_hash != hasher.hash("1.2.3.5")
    assert hasher.hash("2001:db8::1") == hasher.hash("2001:db8::2")  # same /64
    assert hasher.hash(None) == "" and hasher.hash("not an address") == ""
