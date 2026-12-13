"""Accounts, sessions, throttling and audit on real Postgres and Redis."""

from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from scb_api.admin.errors import Conflict
from scb_api.admin.ports import RemoteAccessRecord
from scb_api.admin.runtime import AdminRuntime
from scb_api.admin.security.sessions import SessionManager
from scb_api.admin.services.identity import AdminIpHasher, SqlAuditSink
from scb_api.admin.services.remote_access import SqlRemoteAccessStore
from scb_core.abuse import IdentityResolver
from scb_core.crypto import DecryptionError
from scb_core.db.enums import AdminRole
from scb_core.db.models import Admin, AdminRecoveryCode, AdminSession, RequestRecord
from scb_core.redis_store import RedisStore
from sqlalchemy import select, update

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
    b = await real.directory.create(
        "other@example.com", real.hasher.hash(PASSWORD), AdminRole.VIEWER, {}
    )
    async with real.database.session() as s:
        admin_row = await s.get(Admin, a.id)
    assert admin_row is not None
    seed = admin_row.totp_secret
    await real.directory.set_totp_secret(b.id, seed)
    r = await real.post("/auth/login", json={"email": "other@example.com", "password": PASSWORD})
    real.csrf = r.json()["csrf_token"]
    resp = await real.post("/auth/totp/verify", json={"code": real.fresh_code()})
    assert resp.status_code == 500  # sealed to a different row; never accepted


async def test_recovery_codes_are_stored_as_keyed_hashes_and_spent_once(
    real: RealHarness,
) -> None:
    rec = await real.add_admin(totp=False)
    r = await real.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    real.csrf = r.json()["csrf_token"]
    secret = (await real.post("/auth/totp/setup")).json()["secret"]
    ok = await real.post("/auth/totp/verify", json={"code": real.fresh_code(secret)})
    codes = ok.json()["recovery_codes"]
    assert len(codes) == 10 and ok.json()["recovery_codes_left"] == 10
    async with real.database.session() as s:
        rows = list(await s.scalars(select(AdminRecoveryCode)))
    assert len(rows) == 10 and {row.admin_id for row in rows} == {rec.id}
    assert not any(c.replace("-", "") in row.code_hash for c in codes for row in rows)
    real.csrf = ok.json()["csrf_token"]
    assert (await real.post("/auth/logout")).status_code == 204
    r = await real.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    real.csrf = r.json()["csrf_token"]
    used = await real.post("/auth/totp/verify", json={"code": codes[0]})
    assert used.status_code == 200 and used.json()["recovery_codes_left"] == 9
    real.csrf = used.json()["csrf_token"]
    off = await real.post("/auth/totp/disable", json={"code": real.fresh_code(secret)})
    assert off.status_code == 200, off.text
    async with real.database.session() as s:
        assert not list(await s.scalars(select(AdminRecoveryCode)))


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
        await real.directory.create(EMAIL, "hash", AdminRole.OWNER, {})
    assert await real.directory.count() == 1 and await real.directory.count_active() == 1


async def test_admin_management_end_to_end(admin: RealHarness) -> None:
    body = {"email": "two@example.com", "password": "another-long-password", "role": "editor"}
    r = await admin.post("/admins", json=body)
    assert r.status_code == 201
    other = r.json()["id"]
    assert (
        await admin.post("/admins", json={**body, "email": "TWO@example.com"})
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


class TestRolesOnPostgres:
    async def test_role_and_map_round_trip_through_the_directory(self, real: RealHarness) -> None:
        rec = await real.add_admin(role=AdminRole.CUSTOM, permissions={"bots": "edit"})
        await real.add_admin("keeper@example.com", role=AdminRole.OWNER)
        loaded = await real.directory.get(rec.id)
        assert loaded is not None
        assert loaded.role is AdminRole.CUSTOM and loaded.permissions == {"bots": "edit"}
        await real.directory.set_access(rec.id, AdminRole.VIEWER, {})
        loaded = await real.directory.get(rec.id)
        assert loaded is not None and loaded.role is AdminRole.VIEWER and loaded.permissions == {}

    async def test_a_map_that_is_not_an_object_reads_as_empty(self, real: RealHarness) -> None:
        rec = await real.add_admin(role=AdminRole.CUSTOM)
        async with real.database.session() as s:
            await s.execute(
                update(Admin).where(Admin.id == rec.id).values(permissions=["bots", "edit"])
            )
            await s.commit()
        loaded = await real.directory.get(rec.id)
        assert loaded is not None and loaded.permissions == {}

    async def test_the_last_active_owner_cannot_be_removed(self, real: RealHarness) -> None:
        me = await real.add_admin()
        sleeper = await real.add_admin("sleeper@example.com", role=AdminRole.OWNER)
        await real.directory.set_active(sleeper.id, False)
        with pytest.raises(Conflict):
            await real.directory.set_active(me.id, False)
        with pytest.raises(Conflict):
            await real.directory.set_access(me.id, AdminRole.EDITOR, {})
        with pytest.raises(Conflict):
            await real.directory.delete(me.id)
        loaded = await real.directory.get(me.id)
        assert loaded is not None and loaded.is_active and loaded.role is AdminRole.OWNER
        # With a second active owner the same change is fine.
        await real.directory.set_active(sleeper.id, True)
        await real.directory.set_access(me.id, AdminRole.EDITOR, {})
        await real.directory.delete(me.id)
        assert await real.directory.get(me.id) is None

    async def test_non_owner_changes_ignore_the_owner_rule(self, real: RealHarness) -> None:
        await real.add_admin()
        viewer = await real.add_admin("v@example.com", role=AdminRole.VIEWER)
        await real.directory.set_active(viewer.id, False)
        await real.directory.set_access(viewer.id, AdminRole.CUSTOM, {"cost": "view"})
        await real.directory.delete(viewer.id)

    async def test_two_owners_demoting_each_other_at_once_leaves_one(
        self, real: RealHarness
    ) -> None:
        a = await real.add_admin()
        b = await real.add_admin("b@example.com", role=AdminRole.OWNER)
        results = await asyncio.gather(
            real.directory.set_access(a.id, AdminRole.VIEWER, {}),
            real.directory.set_access(b.id, AdminRole.VIEWER, {}),
            return_exceptions=True,
        )
        assert sum(isinstance(r, Conflict) for r in results) == 1
        assert sum(r is None for r in results) == 1
        owners = [x for x in await real.directory.list() if x.role is AdminRole.OWNER]
        assert len(owners) == 1

    async def test_a_viewer_on_the_real_stack_reads_but_cannot_change(
        self, real: RealHarness
    ) -> None:
        await real.add_admin("keeper@example.com", role=AdminRole.OWNER)
        await real.add_admin("v@example.com", role=AdminRole.VIEWER)
        await real.sign_in("v@example.com")
        me = (await real.get("/auth/me")).json()["admin"]
        assert me["role"] == "viewer" and me["permissions"]["providers"] == "none"
        assert (await real.get("/bots")).status_code == 200
        r = await real.post("/bots", json={"name": "Nope"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
        assert (await real.get("/settings")).status_code == 403

    async def test_role_changes_are_audited_and_end_sessions(self, admin: RealHarness) -> None:
        body = {"email": "two@example.com", "password": "another-long-password", "role": "viewer"}
        other = (await admin.post("/admins", json=body)).json()["id"]
        async with admin.database.session() as s:
            s.add(
                AdminSession(
                    admin_id=UUID(other),
                    token_hash="x" * 64,
                    expires_at=admin.clock.now().replace(year=2030),
                )
            )
            await s.commit()
        r = await admin.patch(f"/admins/{other}", json={"role": "custom"})
        assert r.status_code == 200 and r.json()["permissions"]["bots"] == "view"
        async with admin.database.session() as s:
            left = list(await s.scalars(select(AdminSession).where(AdminSession.admin_id == other)))
            stored = await s.get_one(Admin, UUID(other))
            events = list(
                await s.scalars(
                    select(RequestRecord)
                    .where(RequestRecord.event.like("admin.admin.%"))
                    .order_by(RequestRecord.id)
                )
            )
        assert left == []
        assert stored.role is AdminRole.CUSTOM and stored.permissions["bots"] == "view"
        assert [e.event for e in events] == ["admin.admin.create", "admin.admin.update"]
        assert events[1].details["role"] == "custom"
        assert "another-long-password" not in str([e.details for e in events])


async def test_session_list_touch_and_revoke_in_the_database(real: RealHarness) -> None:
    """Sessions from two sign-ins: listed with their route, touched, revoked one by one."""
    assert real.client is not None
    # The console route is refused while remote access is off, so turn it on first.
    await SqlRemoteAccessStore(real.database).save(
        RemoteAccessRecord(
            enabled=True, console_domain="console.example.com", tunnel_token_sealed=b"x"
        )
    )
    real.client.headers["X-SCB-Route"] = "console"
    rec = await real.add_admin()
    await real.sign_in()
    real.client.headers.pop("X-SCB-Route")
    first = real.client.cookies["__Host-scb_session"]
    real.client.cookies.clear()
    await real.sign_in()
    listed = (await real.get("/auth/sessions")).json()["items"]
    assert [(s["current"], s["route"]) for s in listed] == [(True, "local"), (False, "console")]
    async with real.database.session() as s:
        rows = {r.id: r for r in await s.scalars(select(AdminSession))}
    assert all(r.created_at == r.last_seen_at for r in rows.values())

    real.clock.advance(61)
    assert (await real.get("/auth/me")).status_code == 200
    async with real.database.session() as s:
        seen = await s.scalar(
            select(AdminSession.last_seen_at).where(AdminSession.id == UUID(listed[0]["id"]))
        )
    assert seen == real.clock.now()

    store = real.services.sessions
    assert not await store.delete_by_id(uuid4(), UUID(listed[1]["id"]))
    assert await store.delete_by_id(rec.id, UUID(listed[1]["id"]))
    left = {r.token_hash for r in await store.list_for_admin(rec.id)}
    assert SessionManager.hash_token(first) not in left and len(left) == 1
    assert (await real.post("/auth/sessions/revoke-others")).json() == {"revoked": 0}


async def test_stale_sessions_are_purged_in_the_database(real: RealHarness) -> None:
    """Expired and idle rows go; live ones stay. A sign-in runs the purge."""
    rec = await real.add_admin()
    store = real.services.sessions
    now = real.clock.now()
    hour = timedelta(hours=1)
    await store.create(rec.id, "a" * 64, now - hour, None, None, now=now - 2 * hour)  # expired
    await store.create(rec.id, "b" * 64, now + hour, None, None, now=now - hour)  # idle
    await store.create(rec.id, "c" * 64, now + hour, None, None, now=now)  # live
    assert await store.delete_stale(now, None) == 1
    assert {r.token_hash[0] for r in await store.list_for_admin(rec.id)} == {"b", "c"}
    assert await store.delete_stale(now, now - timedelta(minutes=30)) == 1
    assert {r.token_hash[0] for r in await store.list_for_admin(rec.id)} == {"c"}

    real.clock.advance(3 * 3600)  # "c" is now idle too; signing in clears it
    await real.sign_in()
    assert "c" * 64 not in {r.token_hash for r in await store.list_for_admin(rec.id)}
    assert len(await store.list_for_admin(rec.id)) == 1
