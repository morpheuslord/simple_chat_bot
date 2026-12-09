"""Every route must be guarded; the only open ones are named here."""

from __future__ import annotations

import re
from uuid import uuid4

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from .conftest import Harness

OPEN_ROUTES = {
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/totp/setup"),
    ("POST", "/api/v1/auth/totp/verify"),
    ("GET", "/healthz"),
}
SAFE = {"GET", "HEAD", "OPTIONS"}
INT_PARAMS = {"request_id": "1", "ip_hash": "abc123"}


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
        names = {d.call.__name__ for d in dependant.dependencies if d.call}
        assert {"require_admin", "csrf_protect"} <= names, f"{method} {path}"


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
