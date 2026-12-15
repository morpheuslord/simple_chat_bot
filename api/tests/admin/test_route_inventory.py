"""Every route must be guarded; the only open ones are named here.

Every protected route must also say which dashboard area it belongs to. The
expected areas below are written out by hand on purpose: a new route that
lands in the wrong area, or in none, fails here.
"""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from scb_api.admin.security.guard import AccessRequirement

from .conftest import Harness

OPEN_ROUTES = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/totp/setup"),
    ("POST", "/api/v1/auth/totp/verify"),
    ("POST", "/api/v1/auth/totp/skip"),
    ("GET", "/healthz"),
}
SAFE = {"GET", "HEAD", "OPTIONS"}
INT_PARAMS = {"request_id": "1", "ip_hash": "abc123"}
# The caller's own account: any signed-in user, whatever their role.
AREA_FREE = {
    ("GET", "/api/v1/auth/me"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/password"),
    ("POST", "/api/v1/auth/totp/enrol"),
    ("POST", "/api/v1/auth/totp/enrol/confirm"),
    ("POST", "/api/v1/auth/totp/disable"),
    ("GET", "/api/v1/auth/sessions"),
    ("DELETE", "/api/v1/auth/sessions/{session_id}"),
    ("POST", "/api/v1/auth/sessions/revoke-others"),
    ("POST", "/api/v1/auth/totp/recovery-codes"),
}
# POSTs that only read or calculate, so `view` is enough.
READ_ONLY_POSTS = {
    ("POST", "/api/v1/cost/calculator"),
    ("POST", "/api/v1/bots/{bot_id}/retrieval-preview"),
    ("POST", "/api/v1/system/remote-access/check"),
}
# First match wins, so the more specific paths come first.
EXPECTED_AREAS = [
    (r"^/bots/\{bot_id\}/test-sets", "playground"),
    (r"^/bots/\{bot_id\}/(sources|chunks|images|review|retrieval-preview)", "knowledge"),
    (r"^/(sources|chunks|images)(/|$)", "knowledge"),
    (r"^/(bots|media)(/|$)", "bots"),
    (r"^/(playground|test-sets|test-cases|test-runs)(/|$)", "playground"),
    (r"^/(requests|scores|overview)(/|$)", "requests"),
    (r"^/ip-intel/lookup$", "requests"),
    (r"^/ip-intel/settings$", "settings"),
    (r"^/(bans|exemptions)(/|$)", "bans"),
    (r"^/(providers|prices)(/|$)", "providers"),
    (r"^/cost(/|$)", "cost"),
    (r"^/settings(/|$)", "settings"),
    (r"^/system/remote-access(/|$)", "settings"),
    (r"^/admins(/|$)", "users"),
]


def routes(h: Harness) -> list[tuple[str, str, Dependant]]:
    """Flatten the app's routes (FastAPI keeps included routers lazily)."""
    found: list[tuple[str, str, Dependant]] = []
    for route in h.app.routes:
        if isinstance(route, APIRoute):
            items = [(route.methods, route.path, route.dependant)]
        elif hasattr(route, "effective_route_contexts"):
            items = [(c.methods, c.path, c.dependant) for c in route.effective_route_contexts()]
        else:
            continue
        for methods, path, dependant in items:
            for method in sorted((methods or set()) - {"HEAD", "OPTIONS"}):
                found.append((method, path, dependant))
    return found


def requirements(dependant: Dependant) -> list[AccessRequirement]:
    return [d.call for d in dependant.dependencies if isinstance(d.call, AccessRequirement)]


def expected_area(path: str) -> str | None:
    short = path.removeprefix("/api/v1")
    return next((area for pattern, area in EXPECTED_AREAS if re.match(pattern, short)), None)


def fill(path: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: INT_PARAMS.get(m.group(1), str(uuid4())), path)


async def test_the_app_has_routes_and_the_open_list_is_exactly_as_expected(
    harness: Harness,
) -> None:
    found = routes(harness)
    assert len(found) >= 75
    paths = {(m, p) for m, p, _ in found}
    assert OPEN_ROUTES <= paths


async def test_every_route_rejects_anonymous_callers(harness: Harness) -> None:
    checked = 0
    for method, path, _ in routes(harness):
        if (method, path) in OPEN_ROUTES:
            continue
        resp = await harness.client.request(method, fill(path))  # type: ignore[union-attr]
        assert resp.status_code == 401, f"{method} {path} answered {resp.status_code}"
        assert resp.json()["error"]["code"] == "unauthenticated"
        checked += 1
    assert checked >= 70


async def test_open_routes_still_need_their_own_proof(harness: Harness) -> None:
    for method, path in sorted(OPEN_ROUTES - {("POST", "/api/v1/auth/login"), ("GET", "/healthz")}):
        resp = await harness.client.request(method, path, json={"code": "123456"})  # type: ignore[union-attr]
        assert resp.status_code == 401, path
    login = await harness.client.post("/api/v1/auth/login", json={})  # type: ignore[union-attr]
    assert login.status_code == 422


async def test_every_protected_route_declares_the_auth_dependencies(harness: Harness) -> None:
    for method, path, dependant in routes(harness):
        if (method, path) in OPEN_ROUTES:
            continue
        names = [getattr(d.call, "__name__", type(d.call).__name__) for d in dependant.dependencies]
        assert {"require_admin", "csrf_protect"} <= set(names), f"{method} {path}"
        # The access check reads the admin that require_admin stored, so it must run after it.
        assert names.index("AccessRequirement") > names.index("require_admin"), f"{method} {path}"


async def test_every_protected_route_declares_exactly_one_area_and_level(
    harness: Harness,
) -> None:
    area_free: set[tuple[str, str]] = set()
    checked = 0
    for method, path, dependant in routes(harness):
        reqs = requirements(dependant)
        if (method, path) in OPEN_ROUTES:
            assert reqs == [], f"{method} {path} is open but declares an area"
            continue
        assert len(reqs) == 1, f"{method} {path} declares {len(reqs)} access requirements"
        (req,) = reqs
        if req.area is None:
            area_free.add((method, path))
            continue
        assert req.area.value == expected_area(path), f"{method} {path} is in {req.area}"
        read = method in SAFE or (method, path) in READ_ONLY_POSTS
        assert req.level.value == ("view" if read else "edit"), f"{method} {path}"
        checked += 1
    assert area_free == AREA_FREE
    assert checked >= 65


async def test_every_area_has_routes_to_read_and_to_change(harness: Harness) -> None:
    seen: dict[str, set[str]] = {}
    for _, _, dependant in routes(harness):
        for req in requirements(dependant):
            if req.area is not None:
                seen.setdefault(req.area.value, set()).add(req.level.value)
    assert set(seen) == {
        "bots",
        "knowledge",
        "requests",
        "bans",
        "playground",
        "cost",
        "providers",
        "settings",
        "users",
    }
    # requests and cost are read-only areas today; every other area has both levels.
    for area, levels in seen.items():
        assert levels == ({"view"} if area in {"requests", "cost"} else {"view", "edit"}), area


async def test_every_state_changing_route_needs_a_csrf_token(signed_in: Harness) -> None:
    checked = 0
    for method, path, _ in routes(signed_in):
        if method in SAFE or (method, path) in OPEN_ROUTES:
            continue
        resp = await signed_in.call(method, fill(path).removeprefix("/api/v1"), csrf=False)
        assert resp.status_code == 403, f"{method} {path} answered {resp.status_code}"
        assert resp.json()["error"]["code"] == "csrf_failed"
        checked += 1
    assert checked >= 35


async def test_unknown_paths_and_methods_use_the_envelope(signed_in: Harness) -> None:
    r = await signed_in.get("/nothing-here")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert "request_id" in r.json()
    r = await signed_in.call("PUT", "/auth/me")
    assert r.status_code in (403, 405)


@pytest.mark.parametrize("env,expected", [("production", 404), ("development", 200), ("test", 200)])
async def test_openapi_docs_only_outside_production(env: str, expected: int) -> None:
    h = await Harness(environment=env).open()
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = await h.client.get(path)  # type: ignore[union-attr]
        assert r.status_code == expected, (env, path)
    await h.close()


async def test_healthz_is_open_and_minimal(harness: Harness) -> None:
    r = await harness.client.get("/healthz")  # type: ignore[union-attr]
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_responses_carry_security_headers(harness: Harness) -> None:
    r = await harness.client.get("/healthz")  # type: ignore[union-attr]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-request-id"]
