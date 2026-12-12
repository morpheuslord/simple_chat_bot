"""Fixtures: a fully faked admin app and a small client wrapper."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

import httpx
import pyotp
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from scb_api.admin import AdminAppFactory, AdminConfig, AdminServices, ports
from scb_api.admin.ports import AdminRecord
from scb_api.admin.security.passwords import PasswordHasher
from scb_core.db.enums import AdminRole

from .fakes import (
    FakeBots,
    FakeClock,
    FakeKnowledge,
    FakeProviders,
    FakeSealer,
    MemoryDirectory,
    MemoryEphemeral,
    MemoryRecoveryCodes,
    MemorySessions,
    RecordingAudit,
)

PASSWORD = "correct horse battery staple"
EMAIL = "owner@example.com"


class Harness:
    """Builds the app with fakes and drives it over HTTP."""

    def __init__(self, **config_overrides: Any) -> None:
        self.clock = FakeClock()
        self.sealer = FakeSealer()
        self.ephemeral = MemoryEphemeral(self.clock)
        self.directory = MemoryDirectory(self.clock)
        self.sessions = MemorySessions()
        self.recovery_codes = MemoryRecoveryCodes()
        self.audit = RecordingAudit()
        self.bots = FakeBots()
        self.knowledge = FakeKnowledge(self.clock)
        self.providers = FakeProviders(self.clock)
        self.hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        self.stubs = {
            name: create_autospec(proto, instance=True)
            for name, proto in {
                "request_log": ports.RequestLogService,
                "bans": ports.BanAdminService,
                "prices": ports.PriceService,
                "settings": ports.SettingsService,
                "overview": ports.OverviewService,
                "playground": ports.PlaygroundService,
                "test_lab": ports.LabService,
                "cost": ports.CostService,
            }.items()
        }
        # Two-factor is optional unless a test switches the install-wide rule on.
        self.stubs["settings"].totp_required_for_all.return_value = False
        # Uploads are staged under MEDIA_DIR, so each harness gets its own folder.
        self.media_dir = Path(tempfile.mkdtemp(prefix="scb-admin-media-"))
        self.owns_media_dir = True
        base = {"environment": "test", "csrf_key": b"k" * 32, "media_dir": str(self.media_dir)}
        self.config = AdminConfig(**{**base, **config_overrides})
        self.services = AdminServices(
            clock=self.clock,
            sealer=self.sealer,
            ephemeral=self.ephemeral,
            directory=self.directory,
            sessions=self.sessions,
            audit_sink=self.audit,
            bots=self.bots,
            knowledge=self.knowledge,  # type: ignore[arg-type]
            providers=self.providers,
            password_hasher=self.hasher,
            recovery_codes=self.recovery_codes,
            **self.stubs,
        )
        self.app: FastAPI = AdminAppFactory(self.config, self.services).build()
        self.client: httpx.AsyncClient | None = None
        self.csrf: str | None = None
        self.totp_secret = pyotp.random_base32()

    async def open(self, base_url: str = "https://admin.test") -> Harness:
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        self.client = httpx.AsyncClient(transport=transport, base_url=base_url)
        return self

    def __copy__(self) -> Harness:
        """Tests copy a harness to act as a second browser on the same app.
        The copy shares the media folder but never deletes it."""
        clone = object.__new__(type(self))
        clone.__dict__.update(self.__dict__)
        clone.owns_media_dir = False
        return clone

    async def close(self) -> None:
        if self.client:
            await self.client.aclose()
        if self.owns_media_dir:
            shutil.rmtree(self.media_dir, ignore_errors=True)

    async def add_admin(
        self,
        email: str = EMAIL,
        password: str = PASSWORD,
        *,
        totp: bool = True,
        role: AdminRole = AdminRole.OWNER,
        permissions: dict[str, Any] | None = None,
        totp_required: bool = False,
    ) -> AdminRecord:
        rec = await self.directory.create(
            email, self.hasher.hash(password), role, permissions or {}, totp_required
        )
        if totp:
            await self.directory.set_totp_secret(
                rec.id,
                self.sealer.seal(self.totp_secret.encode(), b"admins.totp:" + str(rec.id).encode()),
            )
        return rec

    def fresh_code(self, secret: str | None = None) -> str:
        """A valid code for a new 30 second step, so replay protection never trips."""
        self.clock.advance(30)
        return pyotp.TOTP(secret or self.totp_secret).at(self.clock.now())

    async def call(
        self,
        method: str,
        path: str,
        *,
        csrf: bool = True,
        headers: dict[str, str] | None = None,
        **kw: Any,
    ) -> httpx.Response:
        assert self.client
        hdrs = dict(headers or {})
        if csrf and self.csrf and "X-CSRF-Token" not in hdrs:
            hdrs["X-CSRF-Token"] = self.csrf
        return await self.client.request(method, f"/api/v1{path}", headers=hdrs, **kw)

    async def get(self, path: str, **kw: Any) -> httpx.Response:
        return await self.call("GET", path, **kw)

    async def post(self, path: str, **kw: Any) -> httpx.Response:
        return await self.call("POST", path, **kw)

    async def patch(self, path: str, **kw: Any) -> httpx.Response:
        return await self.call("PATCH", path, **kw)

    async def put(self, path: str, **kw: Any) -> httpx.Response:
        return await self.call("PUT", path, **kw)

    async def delete(self, path: str, **kw: Any) -> httpx.Response:
        return await self.call("DELETE", path, **kw)

    async def sign_in(self, email: str = EMAIL, password: str = PASSWORD) -> httpx.Response:
        """Full login (password then TOTP). Returns the TOTP response."""
        r = await self.post("/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        r = await self.post("/auth/totp/verify", json={"code": self.fresh_code()})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return r


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    h = await Harness().open()
    yield h
    await h.close()


@pytest.fixture
async def signed_in(harness: Harness) -> Harness:
    await harness.add_admin()
    await harness.sign_in()
    return harness


@pytest.fixture
def secret_config() -> dict[str, Any]:
    return {"bootstrap_password": SecretStr("x" * 12)}
