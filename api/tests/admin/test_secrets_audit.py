"""Secrets stay write-only; audit events record actions, not values."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest
from scb_api.admin.schemas.providers import ProviderOut
from scb_api.admin.security.audit import AuditRecorder

from .conftest import EMAIL, PASSWORD, Harness

API_KEY = "sk-live-SUPER-SECRET-0123456789"


class TestProviderSecrets:
    async def create(self, h: Harness, **over: Any) -> httpx.Response:
        body = {"name": "OpenAI", "kind": "openai", "credentials": {"api_key": API_KEY}, **over}
        return await h.post("/providers", json=body)

    async def test_create_never_returns_the_key(self, signed_in: Harness) -> None:
        r = await self.create(signed_in)
        assert r.status_code == 201
        assert API_KEY not in r.text
        data = r.json()
        assert data["credentials_set"] is True and data["credential_fields_set"] == ["api_key"]
        assert "credentials" not in data and "api_key" not in data

    async def test_list_get_and_update_never_return_it(self, signed_in: Harness) -> None:
        pid = (await self.create(signed_in)).json()["id"]
        assert API_KEY not in (await signed_in.get("/providers")).text
        upd = await signed_in.patch(
            f"/providers/{pid}", json={"credentials": {"api_key": "sk-new-ROTATED-999"}}
        )
        assert upd.status_code == 200 and "sk-new-ROTATED-999" not in upd.text
        assert (
            signed_in.providers.stored_credentials[__import__("uuid").UUID(pid)]["api_key"]
            == "sk-new-ROTATED-999"
        )

    async def test_audit_trail_has_field_names_only(self, signed_in: Harness) -> None:
        await self.create(signed_in)
        dump = json.dumps(signed_in.audit.events, default=str)
        assert API_KEY not in dump
        event = next(e for e in signed_in.audit.events if e["event"] == "admin.provider.create")
        assert event["details"]["fields"] == ["api_key"]

    @pytest.mark.parametrize(
        "body",
        [
            {"kind": "openai", "credentials": {}},
            {"kind": "openai", "credentials": {"access_key_id": API_KEY}},
            {"kind": "openai", "credentials": {"api_key": API_KEY, "extra": API_KEY}},
            {"kind": "bedrock", "credentials": {"api_key": API_KEY}},
            {
                "kind": "bedrock",
                "credentials": {"access_key_id": API_KEY, "secret_access_key": API_KEY},
            },
            {"kind": "ollama", "credentials": {}},
            {"kind": "openai_compatible", "credentials": {"api_key": API_KEY}},
            {
                "kind": "openai",
                "credentials": {"api_key": API_KEY},
                "base_url": "file:///etc/passwd",
            },
            {"kind": "openai", "credentials": {"api_key": API_KEY}, "base_url": "ftp://x"},
            {"kind": "openai", "credentials": {"api_key": "x" * 5000}},
            {"kind": "openai", "credentials": {"api_key": ""}},
            {"kind": "openai", "credentials": {"api_key": 12345}},
            {"kind": "skynet", "credentials": {"api_key": API_KEY}},
            {"kind": "openai", "credentials": {"api_key": API_KEY}, "id": str(uuid4())},
        ],
    )
    async def test_invalid_creates_do_not_echo_secrets(self, signed_in: Harness, body: Any) -> None:
        r = await signed_in.post("/providers", json={"name": "p", **body})
        assert r.status_code == 422, r.text
        assert API_KEY not in r.text
        assert not signed_in.providers.rows

    async def test_ollama_with_url_and_no_key_is_fine(self, signed_in: Harness) -> None:
        r = await signed_in.post(
            "/providers",
            json={"name": "local", "kind": "ollama", "base_url": "http://10.0.0.5:11434"},
        )
        assert r.status_code == 201 and r.json()["credentials_set"] is False

    async def test_bedrock_needs_all_fields(self, signed_in: Harness) -> None:
        creds = {"access_key_id": "AKIAX", "secret_access_key": "sekrit", "region": "us-east-1"}
        r = await signed_in.post(
            "/providers", json={"name": "b", "kind": "bedrock", "credentials": creds}
        )
        assert r.status_code == 201
        assert r.json()["credential_fields_set"] == ["access_key_id", "region", "secret_access_key"]
        assert "sekrit" not in r.text

    async def test_patch_rejects_unknown_credential_field(self, signed_in: Harness) -> None:
        pid = (await self.create(signed_in)).json()["id"]
        r = await signed_in.patch(f"/providers/{pid}", json={"credentials": {"password": API_KEY}})
        assert r.status_code == 422 and API_KEY not in r.text

    async def test_provider_model_cannot_carry_credentials(self) -> None:
        assert not [
            f for f in ProviderOut.model_fields if "secret" in f or f in ("credentials", "api_key")
        ]
        with pytest.raises(ValueError):
            ProviderOut(**{**_provider_fields(), "credentials": {"api_key": "x"}})


def _provider_fields() -> dict[str, Any]:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return {
        "id": uuid4(),
        "name": "p",
        "kind": "openai",
        "base_url": None,
        "enabled": True,
        "credentials_set": True,
        "credential_fields_set": ["api_key"],
        "created_at": now,
        "updated_at": now,
    }


class TestAudit:
    async def test_state_changes_are_audited_with_the_actor(self, signed_in: Harness) -> None:
        bot = (await signed_in.post("/bots", json={"name": "x"})).json()
        await signed_in.patch(f"/bots/{bot['id']}", json={"enabled": False})
        events = [e["event"] for e in signed_in.audit.events]
        assert "admin.bot.create" in events and "admin.bot.update" in events
        update = next(e for e in signed_in.audit.events if e["event"] == "admin.bot.update")
        admin_id = next(iter(signed_in.directory.rows))
        assert update["admin_id"] == admin_id and str(update["bot_id"]) == bot["id"]
        assert update["details"]["fields"] == ["enabled"]

    async def test_failed_login_is_logged_without_credentials(self, harness: Harness) -> None:
        await harness.add_admin()
        await harness.post("/auth/login", json={"email": EMAIL, "password": "hunter2-hunter2"})
        dump = json.dumps(harness.audit.events, default=str)
        assert "admin.auth.login_failed" in dump
        assert "hunter2" not in dump and EMAIL not in dump

    async def test_login_and_logout_are_logged(self, signed_in: Harness) -> None:
        await signed_in.post("/auth/logout")
        events = [e["event"] for e in signed_in.audit.events]
        assert events[:1] == ["admin.auth.login"] and "admin.auth.logout" in events

    async def test_rejected_requests_are_not_audited(self, signed_in: Harness) -> None:
        before = len(signed_in.audit.events)
        await signed_in.post("/bots", json={"name": ""})
        await signed_in.post("/bots", json={"name": "x"}, csrf=False)
        assert len(signed_in.audit.events) == before

    async def test_password_change_event_has_no_passwords(self, signed_in: Harness) -> None:
        await signed_in.post(
            "/auth/password",
            json={"current_password": PASSWORD, "new_password": "a-brand-new-password"},
        )
        dump = json.dumps(signed_in.audit.events, default=str)
        assert PASSWORD not in dump and "a-brand-new-password" not in dump

    def test_scrub_redacts_secret_looking_keys(self) -> None:
        clean = AuditRecorder._scrub(
            {"password": "p", "api_key": "k", "csrf_token": "t", "fields": ["a"], "id": uuid4()}
        )
        assert clean["password"] == clean["api_key"] == clean["csrf_token"] == "[redacted]"
        assert clean["fields"] == ["a"] and isinstance(clean["id"], str)
