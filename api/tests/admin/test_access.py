"""Roles, areas and levels: who may use which route, and how users are managed."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from scb_api.admin.auth_service import AdminAccountService, AdminBootstrapper
from scb_api.admin.errors import Conflict
from scb_api.admin.ports import AdminRecord
from scb_api.admin.schemas.auth import AdminUpdate
from scb_api.admin.security.access import AccessPolicy
from scb_api.admin.security.guard import AccessRequirement
from scb_api.admin.security.sessions import SessionManager
from scb_api.admin.security.totp import TotpPolicy
from scb_core.db.enums import AccessLevel, AdminArea, AdminRole

from .conftest import PASSWORD, Harness
from .test_route_inventory import (
    AREA_FREE,
    OPEN_ROUTES,
    READ_ONLY_POSTS,
    SAFE,
    expected_area,
    fill,
    routes,
)

E, V, N = "edit", "view", "none"
AREAS = [
    "bots",
    "knowledge",
    "requests",
    "bans",
    "playground",
    "cost",
    "providers",
    "settings",
    "users",
]
# The documented presets, written out by hand so the code is checked against the docs.
PRESETS: dict[str, dict[str, str]] = {
    "owner": dict.fromkeys(AREAS, E),
    "editor": {
        "bots": E,
        "knowledge": E,
        "requests": V,
        "bans": E,
        "playground": E,
        "cost": V,
        "providers": V,
        "settings": N,
        "users": N,
    },
    "viewer": {
        "bots": V,
        "knowledge": V,
        "requests": V,
        "bans": V,
        "playground": V,
        "cost": V,
        "providers": N,
        "settings": N,
        "users": N,
    },
}
NEW_PASSWORD = "another-long-password"
NOW = datetime(2026, 12, 10, tzinfo=UTC)


def full(partial: dict[str, str]) -> dict[str, str]:
    """A complete map: areas left out are `none`."""
    return {area: partial.get(area, N) for area in AREAS}


def record(
    role: AdminRole | str, permissions: dict[str, Any] | None = None, *, active: bool = True
) -> AdminRecord:
    return AdminRecord(
        uuid4(), "x@example.com", "h", None, active, NOW, cast(AdminRole, role), permissions or {}
    )


UserFactory = Callable[..., Awaitable[tuple[Harness, AdminRecord]]]


@pytest.fixture
async def user(harness: Harness) -> AsyncIterator[UserFactory]:
    """Adds a user with a role and gives back a signed-in client for them.

    The clients share the app, directory and sessions with `harness`.
    """
    opened: list[Harness] = []

    async def make(
        email: str, role: AdminRole, permissions: dict[str, str] | None = None
    ) -> tuple[Harness, AdminRecord]:
        rec = await harness.add_admin(email, role=role, permissions=permissions)
        client = copy.copy(harness)
        await client.open()
        client.csrf = None
        await client.sign_in(email)
        opened.append(client)
        return client, rec

    yield make
    for client in opened:
        await client.close()


@pytest.fixture
async def owner(harness: Harness, user: UserFactory) -> tuple[Harness, AdminRecord]:
    return await user("owner@example.com", AdminRole.OWNER)


def sessions_of(h: Harness, admin_id: UUID) -> int:
    return sum(r.admin_id == admin_id for r in h.sessions.rows.values())


def user_events(h: Harness) -> list[dict[str, Any]]:
    return [e for e in h.audit.events if e["event"].startswith("admin.admin.")]


# ---- the policy on its own ----


class TestAccessLevel:
    @pytest.mark.parametrize(
        "have,need,ok",
        [
            (E, E, True),
            (E, V, True),
            (E, N, True),
            (V, E, False),
            (V, V, True),
            (V, N, True),
            (N, E, False),
            (N, V, False),
            (N, N, True),
        ],
    )
    def test_each_level_includes_the_ones_below(self, have: str, need: str, ok: bool) -> None:
        assert AccessLevel(have).covers(AccessLevel(need)) is ok


class TestAccessPolicy:
    @pytest.mark.parametrize("role", ["owner", "editor", "viewer"])
    def test_presets_match_the_documented_table(self, role: str) -> None:
        got = AccessPolicy.effective(AdminRole(role), {})
        assert {a.value: lvl.value for a, lvl in got.items()} == PRESETS[role]

    def test_owner_cannot_be_restricted_by_a_stored_map(self) -> None:
        got = AccessPolicy.effective(AdminRole.OWNER, dict.fromkeys(AREAS, N))
        assert set(got.values()) == {AccessLevel.EDIT}

    def test_presets_ignore_whatever_is_stored(self) -> None:
        got = AccessPolicy.effective(AdminRole.VIEWER, {"users": E, "settings": E})
        assert got[AdminArea.USERS] == AccessLevel.NONE
        assert got[AdminArea.SETTINGS] == AccessLevel.NONE

    def test_custom_uses_the_stored_map_and_missing_areas_are_none(self) -> None:
        got = AccessPolicy.effective(AdminRole.CUSTOM, {"bots": E, "cost": V})
        assert {a.value: lvl.value for a, lvl in got.items()} == full({"bots": E, "cost": V})

    @pytest.mark.parametrize(
        "junk", ["admin", "EDIT", " edit", "", None, 1, 2.5, True, ["edit"], {"level": "edit"}]
    )
    def test_custom_values_we_do_not_know_count_as_none(self, junk: Any) -> None:
        got = AccessPolicy.effective(AdminRole.CUSTOM, {"bots": junk})
        assert got[AdminArea.BOTS] == AccessLevel.NONE

    def test_unknown_area_keys_are_ignored(self) -> None:
        got = AccessPolicy.effective(AdminRole.CUSTOM, {"root": E, "*": E, "BOTS": E})
        assert set(got.values()) == {AccessLevel.NONE}
        assert set(got) == set(AdminArea)

    def test_a_role_we_do_not_know_gets_nothing(self) -> None:
        got = AccessPolicy.effective(cast(AdminRole, "superuser"), dict.fromkeys(AREAS, E))
        assert set(got.values()) == {AccessLevel.NONE}

    def test_inactive_users_are_never_allowed(self) -> None:
        assert AccessPolicy.allows(record(AdminRole.OWNER), AdminArea.BOTS, AccessLevel.VIEW)
        gone = record(AdminRole.OWNER, active=False)
        assert not AccessPolicy.allows(gone, AdminArea.BOTS, AccessLevel.VIEW)

    @pytest.mark.parametrize(
        "actor,target,ok",
        [
            (("owner", {}), ("owner", {}), True),
            (("owner", {}), ("custom", dict.fromkeys(AREAS, E)), True),
            (("editor", {}), ("owner", {}), False),
            (("editor", {}), ("viewer", {}), True),
            (("viewer", {}), ("editor", {}), False),
            (("custom", dict.fromkeys(AREAS, E)), ("owner", {}), False),
            (("custom", dict.fromkeys(AREAS, E)), ("editor", {}), True),
            (("custom", {"users": E}), ("viewer", {}), False),
            (("custom", {"users": E}), ("custom", {}), True),
            (("custom", {"users": E, "bots": V}), ("custom", {"bots": E}), False),
            (("custom", {"users": E, "bots": E}), ("custom", {"bots": V}), True),
            (("custom", {"users": E}), ("custom", {"users": E}), True),
        ],
    )
    def test_reach_is_never_wider_than_your_own(
        self, actor: tuple[str, dict[str, str]], target: tuple[str, dict[str, str]], ok: bool
    ) -> None:
        me = record(AdminRole(actor[0]), actor[1])
        assert AccessPolicy.reaches(me, AdminRole(target[0]), target[1]) is ok

    def test_only_custom_stores_a_map_and_it_is_complete(self) -> None:
        assert AccessPolicy.to_store(AdminRole.EDITOR, {AdminArea.BOTS: AccessLevel.EDIT}) == {}
        assert AccessPolicy.to_store(AdminRole.OWNER, {}) == {}
        stored = AccessPolicy.to_store(AdminRole.CUSTOM, {AdminArea.BOTS: AccessLevel.EDIT})
        assert stored == full({"bots": E})


class TestAccessRequirement:
    async def test_no_admin_on_the_request_is_refused(self) -> None:
        req = AccessRequirement(AdminArea.BOTS, AccessLevel.VIEW)
        with pytest.raises(Exception) as caught:
            await req(cast(Any, SimpleNamespace(state=SimpleNamespace())))
        assert getattr(caught.value, "status_code", None) == 401

    async def test_an_inactive_admin_is_refused_even_for_own_account_routes(self) -> None:
        req = AccessRequirement(None, AccessLevel.VIEW)
        state = SimpleNamespace(admin=record(AdminRole.OWNER, active=False))
        with pytest.raises(Exception) as caught:
            await req(cast(Any, SimpleNamespace(state=state)))
        assert getattr(caught.value, "status_code", None) == 401

    async def test_missing_access_is_a_403_naming_the_area(self) -> None:
        req = AccessRequirement(AdminArea.PROVIDERS, AccessLevel.EDIT)
        state = SimpleNamespace(admin=record(AdminRole.VIEWER))
        with pytest.raises(Exception) as caught:
            await req(cast(Any, SimpleNamespace(state=state)))
        err = caught.value
        assert getattr(err, "status_code", None) == 403
        assert getattr(err, "code", None) == "forbidden"
        assert "providers" in str(err)


# ---- every role against every route ----

SCENARIOS: dict[str, tuple[AdminRole, dict[str, Any] | None, dict[str, str]]] = {
    "owner": (AdminRole.OWNER, None, PRESETS["owner"]),
    "editor": (AdminRole.EDITOR, None, PRESETS["editor"]),
    "viewer": (AdminRole.VIEWER, None, PRESETS["viewer"]),
    "custom-nothing": (AdminRole.CUSTOM, {}, full({})),
    "custom-bots-view": (AdminRole.CUSTOM, {"bots": V}, full({"bots": V})),
    "custom-mixed": (
        AdminRole.CUSTOM,
        {"knowledge": E, "providers": V, "users": V, "settings": E},
        full({"knowledge": E, "providers": V, "users": V, "settings": E}),
    ),
    "custom-everything": (AdminRole.CUSTOM, dict.fromkeys(AREAS, E), dict.fromkeys(AREAS, E)),
    "custom-garbage": (
        AdminRole.CUSTOM,
        {"bots": "admin", "root": E, "knowledge": ["edit"], "cost": None, "requests": "VIEW"},
        full({}),
    ),
}


class TestRoleMatrix:
    @pytest.mark.parametrize("name", list(SCENARIOS))
    async def test_each_route_is_open_exactly_to_the_roles_that_reach_it(
        self, harness: Harness, user: UserFactory, name: str
    ) -> None:
        role, stored, expected = SCENARIOS[name]
        await harness.add_admin("keeper@example.com", role=AdminRole.OWNER)
        client, _ = await user("subject@example.com", role, stored)
        checked = 0
        for method, path, _ in routes(harness):
            if (method, path) in OPEN_ROUTES | AREA_FREE:
                continue
            area = expected_area(path)
            assert area is not None
            read = method in SAFE or (method, path) in READ_ONLY_POSTS
            allowed = AccessLevel(expected[area]).covers(
                AccessLevel.VIEW if read else AccessLevel.EDIT
            )
            r = await client.call(method, fill(path).removeprefix("/api/v1"))
            denied = r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
            assert denied is not allowed, f"{name}: {method} {path} -> {r.status_code} {r.text}"
            checked += 1
        assert checked >= 65

    @pytest.mark.parametrize("name", list(SCENARIOS))
    async def test_own_account_routes_work_for_every_role(
        self, harness: Harness, user: UserFactory, name: str
    ) -> None:
        role, stored, expected = SCENARIOS[name]
        await harness.add_admin("keeper@example.com", role=AdminRole.OWNER)
        client, _ = await user("subject@example.com", role, stored)
        me = await client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["admin"]["role"] == role.value
        assert me.json()["admin"]["permissions"] == expected
        r = await client.post(
            "/auth/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
        )
        assert r.status_code == 204
        assert (await client.post("/auth/logout")).status_code == 204
        assert (await client.get("/auth/me")).status_code == 401

    async def test_a_refusal_uses_the_error_envelope_and_says_what_is_missing(
        self, harness: Harness, user: UserFactory
    ) -> None:
        await harness.add_admin("keeper@example.com", role=AdminRole.OWNER)
        client, _ = await user("v@example.com", AdminRole.VIEWER)
        r = await client.post("/bots", json={"name": "Nope"})
        assert r.status_code == 403
        body = r.json()
        assert body["error"] == {"code": "forbidden", "message": "Your account cannot change bots."}
        assert body["request_id"]
        r = await client.get("/providers")
        assert r.json()["error"]["message"] == "Your account cannot see providers."

    async def test_csrf_is_still_checked_before_access(
        self, harness: Harness, user: UserFactory
    ) -> None:
        await harness.add_admin("keeper@example.com", role=AdminRole.OWNER)
        client, _ = await user("v@example.com", AdminRole.VIEWER)
        r = await client.call("POST", "/bots", csrf=False, json={"name": "x"})
        assert r.json()["error"]["code"] == "csrf_failed"

    async def test_a_lowered_role_takes_effect_on_the_next_request(
        self, harness: Harness, user: UserFactory
    ) -> None:
        await harness.add_admin("keeper@example.com", role=AdminRole.OWNER)
        client, rec = await user("e@example.com", AdminRole.EDITOR)
        assert (await client.post("/bots", json={"name": "A"})).status_code == 201
        # Changed behind the API's back: no session is ended, the role is still read fresh.
        await harness.directory.set_access(rec.id, AdminRole.VIEWER, {})
        assert (await client.post("/bots", json={"name": "B"})).status_code == 403
        assert (await client.get("/bots")).status_code == 200


# ---- listing and /auth/me ----


class TestListing:
    async def test_list_shows_role_effective_access_and_no_secrets(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        await h.add_admin("c@example.com", role=AdminRole.CUSTOM, permissions={"cost": V})
        await h.add_admin("v@example.com", role=AdminRole.VIEWER, totp=False)
        items = (await h.get("/admins")).json()["items"]
        by_email = {i["email"]: i for i in items}
        assert set(by_email["owner@example.com"]) == {
            "id",
            "email",
            "is_active",
            "role",
            "permissions",
            "totp_enrolled",
            "totp_required",
            "totp_enforced",
            "created_at",
        }
        assert by_email["owner@example.com"]["permissions"] == PRESETS["owner"]
        assert by_email["c@example.com"]["permissions"] == full({"cost": V})
        assert by_email["v@example.com"]["role"] == "viewer"
        assert by_email["v@example.com"]["totp_enrolled"] is False
        text = str(items)
        assert "hash" not in text and "argon2" not in text and "sealed" not in text

    async def test_users_view_may_list_but_not_change(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        client, _ = await user("uv@example.com", AdminRole.CUSTOM, {"users": V})
        assert (await client.get("/admins")).status_code == 200
        r = await client.post(
            "/admins", json={"email": "n@example.com", "password": NEW_PASSWORD, "role": "viewer"}
        )
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"


# ---- creating users ----


class TestCreate:
    @pytest.mark.parametrize("role", ["owner", "editor", "viewer"])
    async def test_owner_creates_each_preset(
        self, owner: tuple[Harness, AdminRecord], role: str
    ) -> None:
        h, _ = owner
        r = await h.post(
            "/admins", json={"email": f"{role}@x.example", "password": NEW_PASSWORD, "role": role}
        )
        assert r.status_code == 201, r.text
        assert r.json()["role"] == role and r.json()["permissions"] == PRESETS[role]
        stored = h.directory.rows[UUID(r.json()["id"])]
        assert stored.role == AdminRole(role) and stored.permissions == {}

    async def test_custom_stores_a_complete_map(self, owner: tuple[Harness, AdminRecord]) -> None:
        h, _ = owner
        body = {
            "email": "c@x.example",
            "password": NEW_PASSWORD,
            "role": "custom",
            "permissions": {"bots": "edit", "cost": "view"},
        }
        r = await h.post("/admins", json=body)
        assert r.status_code == 201
        assert r.json()["permissions"] == full({"bots": E, "cost": V})
        assert h.directory.rows[UUID(r.json()["id"])].permissions == full({"bots": E, "cost": V})

    async def test_custom_with_an_empty_map_has_no_access(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, _ = owner
        body = {"email": "c@x.example", "password": NEW_PASSWORD, "role": "custom"}
        r = await h.post("/admins", json={**body, "permissions": {}})
        assert r.status_code == 201 and set(r.json()["permissions"].values()) == {N}

    @pytest.mark.parametrize(
        "extra",
        [
            {},  # no role at all
            {"role": None},
            {"role": "superuser"},
            {"role": "Owner"},
            {"role": ""},
            {"role": 1},
            {"role": "custom"},  # custom needs a map
            {"role": "custom", "permissions": None},
            {"role": "editor", "permissions": {"bots": "edit"}},  # map only for custom
            {"role": "owner", "permissions": {}},
            {"role": "custom", "permissions": {"root": "edit"}},
            {"role": "custom", "permissions": {"": "edit"}},
            {"role": "custom", "permissions": {"bots": "admin"}},
            {"role": "custom", "permissions": {"bots": "EDIT"}},
            {"role": "custom", "permissions": {"bots": None}},
            {"role": "custom", "permissions": {"bots": 2}},
            {"role": "custom", "permissions": ["bots"]},
            {"role": "custom", "permissions": "edit"},
            {"role": "viewer", "is_owner": True},
            {"role": "viewer", "totp_enrolled": True},
        ],
    )
    async def test_bad_bodies_are_422(
        self, owner: tuple[Harness, AdminRecord], extra: dict[str, Any]
    ) -> None:
        h, _ = owner
        body = {"email": "n@x.example", "password": NEW_PASSWORD, **extra}
        r = await h.post("/admins", json=body)
        assert r.status_code == 422, (extra, r.text)
        assert r.json()["error"]["code"] == "validation_error"
        assert len(h.directory.rows) == 1

    async def test_only_an_owner_creates_an_owner(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        boss, _ = await user("boss@example.com", AdminRole.CUSTOM, dict.fromkeys(AREAS, E))
        r = await boss.post(
            "/admins", json={"email": "o2@x.example", "password": NEW_PASSWORD, "role": "owner"}
        )
        assert r.status_code == 403
        assert r.json()["error"]["message"] == "Only an owner can make someone an owner."
        assert await h.directory.find_by_email("o2@x.example") is None

    async def test_a_manager_cannot_hand_out_more_than_they_have(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        manager, _ = await user("m@example.com", AdminRole.CUSTOM, {"users": E, "bots": E})
        base = {"password": NEW_PASSWORD}
        wider: list[dict[str, Any]] = [
            {"email": "a@x.example", "role": "editor"},
            {"email": "b@x.example", "role": "viewer"},  # viewer sees knowledge, cost, ...
            {"email": "c@x.example", "role": "custom", "permissions": {"providers": "view"}},
        ]
        for body in wider:
            r = await manager.post("/admins", json={**base, **body})
            assert r.status_code == 403, body
            assert await h.directory.find_by_email(body["email"]) is None
        within = {"email": "d@x.example", "role": "custom", "permissions": {"bots": "view"}}
        assert (await manager.post("/admins", json={**base, **within})).status_code == 201
        same = {"email": "e@x.example", "role": "custom", "permissions": {"users": E, "bots": E}}
        assert (await manager.post("/admins", json={**base, **same})).status_code == 201

    async def test_duplicate_email_is_still_a_conflict(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, _ = owner
        body = {"email": "OWNER@example.com", "password": NEW_PASSWORD, "role": "viewer"}
        assert (await h.post("/admins", json=body)).status_code == 409


# ---- changing users ----


class TestUpdate:
    async def test_owner_changes_a_role_and_their_sessions_end(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, me = owner
        target, rec = await user("t@example.com", AdminRole.EDITOR)
        assert sessions_of(h, rec.id) == 1
        r = await h.patch(f"/admins/{rec.id}", json={"role": "viewer"})
        assert r.status_code == 200
        assert r.json()["role"] == "viewer" and r.json()["permissions"] == PRESETS["viewer"]
        assert sessions_of(h, rec.id) == 0
        assert sessions_of(h, me.id) == 1  # the actor stays signed in
        assert (await target.get("/auth/me")).status_code == 401

    async def test_permissions_alone_change_a_custom_user(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("c@example.com", AdminRole.CUSTOM, {"bots": V})
        r = await h.patch(f"/admins/{rec.id}", json={"permissions": {"bots": E, "bans": V}})
        assert r.status_code == 200
        assert r.json()["permissions"] == full({"bots": E, "bans": V})
        assert sessions_of(h, rec.id) == 0

    async def test_permissions_alone_on_a_preset_user_are_422(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("e@example.com", AdminRole.EDITOR)
        r = await h.patch(f"/admins/{rec.id}", json={"permissions": {"bots": V}})
        assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
        assert h.directory.rows[rec.id].role == AdminRole.EDITOR
        assert sessions_of(h, rec.id) == 1  # nothing changed, nobody signed out

    @pytest.mark.parametrize(
        "body",
        [
            {"role": "editor", "permissions": {"bots": "edit"}},
            {"role": "superuser"},
            {"permissions": {"bots": "root"}},
            {"permissions": {"everything": "edit"}},
            {"permissions": []},
            {"role": "custom", "permissions": "all"},
            {"email": "new@example.com"},
            {"totp_enrolled": False},
        ],
    )
    async def test_bad_update_bodies_are_422(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory, body: dict[str, Any]
    ) -> None:
        h, _ = owner
        _, rec = await user("c@example.com", AdminRole.CUSTOM, {"bots": V})
        r = await h.patch(f"/admins/{rec.id}", json=body)
        assert r.status_code == 422, (body, r.text)
        assert h.directory.rows[rec.id].permissions == {"bots": V}

    async def test_turning_a_preset_into_custom_keeps_their_access(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("e@example.com", AdminRole.EDITOR)
        r = await h.patch(f"/admins/{rec.id}", json={"role": "custom"})
        assert r.status_code == 200
        assert r.json()["role"] == "custom" and r.json()["permissions"] == PRESETS["editor"]
        assert h.directory.rows[rec.id].permissions == PRESETS["editor"]

    async def test_back_to_a_preset_drops_the_stored_map(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("c@example.com", AdminRole.CUSTOM, {"settings": E})
        r = await h.patch(f"/admins/{rec.id}", json={"role": "viewer"})
        assert r.json()["permissions"] == PRESETS["viewer"]
        assert h.directory.rows[rec.id].permissions == {}

    @pytest.mark.parametrize(
        "body",
        [{"role": "viewer"}, {"role": "owner"}, {"permissions": {"bots": "edit"}}],
    )
    async def test_nobody_changes_their_own_role_or_access(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory, body: dict[str, Any]
    ) -> None:
        h, me = owner
        r = await h.patch(f"/admins/{me.id}", json=body)
        assert r.status_code == 409
        assert r.json()["error"]["message"] == "You cannot change your own role or access."
        assert h.directory.rows[me.id].role == AdminRole.OWNER
        manager, rec = await user("m@example.com", AdminRole.CUSTOM, {"users": E})
        r = await manager.patch(f"/admins/{rec.id}", json={"permissions": dict.fromkeys(AREAS, E)})
        assert r.status_code == 409
        assert h.directory.rows[rec.id].permissions == {"users": E}

    async def test_an_owner_promotes_and_demotes_another_owner(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("v@example.com", AdminRole.VIEWER)
        assert (await h.patch(f"/admins/{rec.id}", json={"role": "owner"})).json()[
            "role"
        ] == "owner"
        assert (await h.patch(f"/admins/{rec.id}", json={"role": "editor"})).json()[
            "role"
        ] == "editor"

    async def test_an_empty_change_changes_nothing_and_signs_nobody_out(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("v@example.com", AdminRole.VIEWER)
        r = await h.patch(f"/admins/{rec.id}", json={})
        assert r.status_code == 200 and r.json()["role"] == "viewer"
        assert sessions_of(h, rec.id) == 1

    async def test_role_and_deactivation_in_one_call(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("o@example.com", AdminRole.OWNER)
        r = await h.patch(f"/admins/{rec.id}", json={"role": "viewer", "is_active": False})
        assert r.status_code == 200
        assert r.json()["role"] == "viewer" and r.json()["is_active"] is False
        r = await h.patch(f"/admins/{rec.id}", json={"is_active": True})
        assert r.json()["is_active"] is True

    async def test_unknown_and_malformed_ids(self, owner: tuple[Harness, AdminRecord]) -> None:
        h, _ = owner
        assert (await h.patch(f"/admins/{uuid4()}", json={"role": "viewer"})).status_code == 404
        assert (await h.patch("/admins/not-a-uuid", json={"role": "viewer"})).status_code == 422


class TestManagersWhoAreNotOwners:
    async def test_owners_are_out_of_reach(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, me = owner
        boss, _ = await user("boss@example.com", AdminRole.CUSTOM, dict.fromkeys(AREAS, E))
        attempts = [
            ("PATCH", {"is_active": False}),
            ("PATCH", {"password": "taken-over-password"}),
            ("PATCH", {"role": "viewer"}),
            ("POST-reset", None),
            ("DELETE", None),
        ]
        for verb, body in attempts:
            if verb == "PATCH":
                r = await boss.patch(f"/admins/{me.id}", json=body)
            elif verb == "DELETE":
                r = await boss.delete(f"/admins/{me.id}")
            else:
                r = await boss.post(f"/admins/{me.id}/reset-totp")
            assert r.status_code == 403, (verb, body, r.text)
        row = h.directory.rows[me.id]
        assert row.is_active and row.role == AdminRole.OWNER and row.totp_secret_sealed
        assert h.hasher.verify(row.password_hash, PASSWORD)

    async def test_a_manager_cannot_promote_anyone_to_owner(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        boss, _ = await user("boss@example.com", AdminRole.CUSTOM, dict.fromkeys(AREAS, E))
        _, rec = await user("v@example.com", AdminRole.VIEWER)
        r = await boss.patch(f"/admins/{rec.id}", json={"role": "owner"})
        assert r.status_code == 403
        assert h.directory.rows[rec.id].role == AdminRole.VIEWER

    async def test_users_with_wider_access_are_out_of_reach(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        manager, _ = await user("m@example.com", AdminRole.CUSTOM, {"users": E, "bots": E})
        _, editor = await user("e@example.com", AdminRole.EDITOR)
        r = await manager.patch(f"/admins/{editor.id}", json={"password": "taken-over-password"})
        assert r.status_code == 403
        assert r.json()["error"]["message"] == "You cannot manage a user with more access than you."
        assert (await manager.post(f"/admins/{editor.id}/reset-totp")).status_code == 403
        assert (await manager.delete(f"/admins/{editor.id}")).status_code == 403
        assert editor.id in h.directory.rows

    async def test_a_manager_handles_users_within_their_reach(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        manager, _ = await user("m@example.com", AdminRole.CUSTOM, {"users": E, "bots": E})
        _, rec = await user("c@example.com", AdminRole.CUSTOM, {"bots": V})
        r = await manager.patch(f"/admins/{rec.id}", json={"permissions": {"bots": E}})
        assert r.status_code == 200
        r = await manager.patch(f"/admins/{rec.id}", json={"permissions": {"cost": V}})
        assert r.status_code == 403  # cost is beyond the manager
        assert (await manager.post(f"/admins/{rec.id}/reset-totp")).status_code == 204
        assert (
            await manager.patch(f"/admins/{rec.id}", json={"is_active": False})
        ).status_code == 200
        assert (await manager.delete(f"/admins/{rec.id}")).status_code == 204
        assert rec.id not in h.directory.rows

    async def test_editors_and_viewers_cannot_manage_users_at_all(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        _, me = owner
        for role in (AdminRole.EDITOR, AdminRole.VIEWER):
            client, _ = await user(f"{role}@example.com", role)
            assert (await client.get("/admins")).status_code == 403
            assert (await client.delete(f"/admins/{me.id}")).status_code == 403
            assert (
                await client.post(
                    "/admins",
                    json={"email": "z@x.example", "password": NEW_PASSWORD, "role": "viewer"},
                )
            ).status_code == 403


# ---- the last owner ----


class TestLastOwner:
    async def test_the_only_owner_cannot_demote_deactivate_or_delete_themselves(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, me = owner
        assert (await h.patch(f"/admins/{me.id}", json={"role": "editor"})).status_code == 409
        assert (await h.patch(f"/admins/{me.id}", json={"is_active": False})).status_code == 409
        assert (await h.delete(f"/admins/{me.id}")).status_code == 409
        assert h.directory.rows[me.id].role == AdminRole.OWNER and h.directory.rows[me.id].is_active

    async def test_inactive_owners_do_not_count(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, me = owner
        sleeper = await h.add_admin("sleeper@example.com", role=AdminRole.OWNER)
        await h.directory.set_active(sleeper.id, False)
        for change in (
            h.directory.set_active(me.id, False),
            h.directory.set_access(me.id, AdminRole.VIEWER, {}),
            h.directory.delete(me.id),
        ):
            with pytest.raises(Conflict):
                await change
        assert h.directory.rows[me.id].is_active and h.directory.rows[me.id].role == "owner"

    async def test_a_second_owner_allows_a_change_until_only_one_is_left(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, me = owner
        other = await h.add_admin("second@example.com", role=AdminRole.OWNER)
        await h.directory.set_access(me.id, AdminRole.VIEWER, {})
        with pytest.raises(Conflict):
            await h.directory.delete(other.id)

    async def test_two_owners_demoting_each_other_leaves_one(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        """Each request was allowed when it started; the directory still keeps one owner."""
        h, me = owner
        _, other = await user("o2@example.com", AdminRole.OWNER)
        sessions = SessionManager(h.config, h.clock, h.directory, h.sessions, h.ephemeral, h.sealer)
        policy = TotpPolicy(h.stubs["settings"])
        accounts = AdminAccountService(h.directory, h.hasher, sessions, policy)
        me_then, other_then = copy.copy(me), copy.copy(other)
        await accounts.update(me_then, other.id, AdminUpdate(role=AdminRole.VIEWER))
        with pytest.raises(Conflict):
            await accounts.update(other_then, me.id, AdminUpdate(role=AdminRole.VIEWER))
        assert h.directory.rows[me.id].role == AdminRole.OWNER


# ---- sessions and inactive users ----


class TestSessionsEnd:
    async def test_deactivation_ends_sessions_and_a_left_over_session_is_useless(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        target, rec = await user("t@example.com", AdminRole.EDITOR)
        await h.patch(f"/admins/{rec.id}", json={"is_active": False})
        assert sessions_of(h, rec.id) == 0
        assert (await target.get("/bots")).status_code == 401
        # Even a session row that survived somehow does not let an inactive user in.
        await h.sessions.create(rec.id, "leftover", h.clock.now().replace(year=2030), None, None)
        assert (await target.get("/bots")).status_code == 401

    async def test_an_inactive_user_cannot_sign_in_whatever_their_role(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, _ = owner
        rec = await h.add_admin("gone@example.com", role=AdminRole.OWNER)
        await h.directory.set_active(rec.id, False)
        r = await h.post("/auth/login", json={"email": "gone@example.com", "password": PASSWORD})
        assert r.status_code == 401

    async def test_password_reset_by_a_manager_ends_sessions(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, _ = owner
        _, rec = await user("t@example.com", AdminRole.VIEWER)
        await h.patch(f"/admins/{rec.id}", json={"password": "a-brand-new-password"})
        assert sessions_of(h, rec.id) == 0

    async def test_changing_one_user_leaves_everyone_else_signed_in(
        self, owner: tuple[Harness, AdminRecord], user: UserFactory
    ) -> None:
        h, me = owner
        _, a = await user("a@example.com", AdminRole.VIEWER)
        bystander, b = await user("b@example.com", AdminRole.VIEWER)
        await h.patch(f"/admins/{a.id}", json={"role": "editor"})
        assert sessions_of(h, b.id) == 1 and sessions_of(h, me.id) == 1
        assert (await bystander.get("/bots")).status_code == 200


# ---- audit ----


class TestAudit:
    async def test_every_user_change_is_audited_with_role_and_access(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, me = owner
        r = await h.post(
            "/admins",
            json={
                "email": "c@x.example",
                "password": NEW_PASSWORD,
                "role": "custom",
                "permissions": {"bots": "view"},
            },
        )
        uid = r.json()["id"]
        await h.patch(f"/admins/{uid}", json={"role": "editor", "password": "a-brand-new-password"})
        await h.post(f"/admins/{uid}/reset-totp")
        await h.delete(f"/admins/{uid}")
        events = user_events(h)
        assert [e["event"] for e in events] == [
            "admin.admin.create",
            "admin.admin.update",
            "admin.admin.reset_totp",
            "admin.admin.delete",
        ]
        assert all(e["admin_id"] == me.id for e in events)
        assert all(e["details"]["target_id"] == uid for e in events)
        created, updated = events[0]["details"], events[1]["details"]
        assert created["role"] == "custom" and created["permissions"] == full({"bots": V})
        assert updated["role"] == "editor" and updated["permissions"] == PRESETS["editor"]
        assert updated["fields"] == ["password", "role"]
        assert NEW_PASSWORD not in str(events) and "a-brand-new-password" not in str(events)

    async def test_refused_changes_write_no_success_event(
        self, owner: tuple[Harness, AdminRecord]
    ) -> None:
        h, me = owner
        await h.patch(f"/admins/{me.id}", json={"role": "viewer"})
        assert user_events(h) == []


class TestBootstrap:
    async def test_the_first_admin_from_the_environment_is_an_owner(self) -> None:
        h = Harness(bootstrap_email="First@Example.com", bootstrap_password="x" * 12)
        made = await AdminBootstrapper(h.config, h.directory, h.hasher).ensure_first_admin()
        assert made is True
        (rec,) = h.directory.rows.values()
        assert rec.email == "first@example.com" and rec.role == AdminRole.OWNER
        assert AccessPolicy.of(rec) == dict.fromkeys(AdminArea, AccessLevel.EDIT)
