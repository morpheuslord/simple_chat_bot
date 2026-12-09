# ruff: noqa: E501, RUF012
"""Bots, media, providers, prices and settings on the real stack."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from scb_core.crypto import DecryptionError
from scb_core.db.models import Media, Provider, SigningKeyRecord
from sqlalchemy import select

from .conftest import RealHarness

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
API_KEY = "sk-live-REAL-STACK-SECRET-42"


async def make_provider(h: RealHarness, **over: Any) -> dict[str, Any]:
    body = {"name": "OpenAI", "kind": "openai", "credentials": {"api_key": API_KEY}, **over}
    r = await h.post("/providers", json=body)
    assert r.status_code == 201, r.text
    created: dict[str, Any] = r.json()
    return created


class TestBots:
    async def test_create_read_update_roundtrip(self, admin: RealHarness) -> None:
        r = await admin.post(
            "/bots",
            json={
                "name": "Sales",
                "allowed_origins": ["https://www.Example.com", "http://localhost:3000"],
                "config": {"persona": "friendly", "limits": {"daily_spend_cap_usd": "3.50"}},
            },
        )
        assert r.status_code == 201, r.text
        bot = r.json()
        assert bot["public_id"].startswith("b_") and bot["enabled"] is True
        assert bot["allowed_origins"] == ["https://www.example.com", "http://localhost:3000"]
        assert bot["config"]["limits"]["daily_spend_cap_usd"] == "3.50"
        again = (await admin.get(f"/bots/{bot['id']}")).json()
        assert again == bot
        upd = await admin.patch(
            f"/bots/{bot['id']}",
            json={"enabled": False, "config": {"look": {"title": "Hello"}, "purpose": "sell"}},
        )
        assert upd.status_code == 200, upd.text
        data = upd.json()
        assert data["enabled"] is False and data["config"]["look"]["title"] == "Hello"
        assert data["config"]["purpose"] == "sell"
        assert data["config"]["persona"] == "friendly"  # untouched sections survive
        assert data["config"]["limits"]["daily_spend_cap_usd"] == "3.50"

    async def test_section_replacement_resets_unsent_fields(self, admin: RealHarness) -> None:
        bot = (
            await admin.post(
                "/bots",
                json={"name": "x", "config": {"look": {"title": "A", "placeholder": "P"}}},
            )
        ).json()
        data = (
            await admin.patch(f"/bots/{bot['id']}", json={"config": {"look": {"title": "B"}}})
        ).json()
        assert data["config"]["look"]["title"] == "B"
        assert data["config"]["look"]["placeholder"] == "Type your question..."

    @pytest.mark.parametrize(
        "config",
        [
            {"restricted_patterns": ["("]},
            {"restricted_patterns": ["a" * 300]},
            {"sales": {"cta_links": [{"label": "x", "url": "http://insecure.example.com"}]}},
            {"limits": {"max_message_chars": "lots"}},
            {"limits": {"daily_spend_cap_usd": "1.234"}},
            {"look": {"colors": {"accent": "blue"}}},
        ],
    )
    async def test_core_validation_surfaces_as_422(
        self, admin: RealHarness, config: dict[str, Any]
    ) -> None:
        bot = (await admin.post("/bots", json={"name": "x"})).json()
        r = await admin.patch(f"/bots/{bot['id']}", json={"config": config})
        assert r.status_code == 422, r.text
        assert "fields" in r.json()["error"]
        stored = (await admin.get(f"/bots/{bot['id']}")).json()
        assert stored["config"] == bot["config"]  # nothing changed

    async def test_bad_origins_are_422(self, admin: RealHarness) -> None:
        for origins in (["https://*.com"], ["http://example.com"], ["https://a.b/"]):
            r = await admin.post("/bots", json={"name": "x", "allowed_origins": origins})
            assert r.status_code == 422, origins

    async def test_unknown_bot(self, admin: RealHarness) -> None:
        assert (await admin.get(f"/bots/{uuid4()}")).status_code == 404
        assert (await admin.patch(f"/bots/{uuid4()}", json={"name": "x"})).status_code == 404
        r = await admin.patch(f"/bots/{uuid4()}", json={"config": {"purpose": "x"}})
        assert r.status_code == 404

    async def test_models_must_name_real_providers(self, admin: RealHarness) -> None:
        ghost = {"provider_id": str(uuid4()), "model_name": "m"}
        r = await admin.post(
            "/bots", json={"name": "x", "config": {"models": {"answer": ghost, "judge": ghost}}}
        )
        assert r.status_code == 422
        provider = await make_provider(admin)
        ref = {"provider_id": provider["id"], "model_name": "gpt-x"}
        bot = (await admin.post("/bots", json={"name": "x"})).json()
        ok = await admin.patch(
            f"/bots/{bot['id']}", json={"config": {"models": {"answer": ref, "judge": ref}}}
        )
        assert ok.status_code == 200 and ok.json()["config"]["models"]["answer"] == ref
        bad = await admin.patch(
            f"/bots/{bot['id']}",
            json={"config": {"models": {"answer": ref, "judge": ghost}}},
        )
        assert bad.status_code == 422
        cleared = await admin.patch(f"/bots/{bot['id']}", json={"config": {"models": None}})
        assert cleared.json()["config"]["models"] is None

    async def test_list_pages(self, admin: RealHarness) -> None:
        for i in range(3):
            await admin.post("/bots", json={"name": f"bot {i}"})
        first = (await admin.get("/bots?limit=2")).json()
        assert len(first["items"]) == 2 and first["next_cursor"]
        second = (await admin.get(f"/bots?limit=2&cursor={first['next_cursor']}")).json()
        assert len(second["items"]) == 1 and second["next_cursor"] is None
        assert (await admin.get("/bots?cursor=not-a-cursor")).status_code == 400

    async def test_embed_snippets_use_the_chat_domain(self, admin: RealHarness) -> None:
        bot = (await admin.post("/bots", json={"name": "x"})).json()
        embed = (await admin.get(f"/bots/{bot['id']}/embed")).json()
        domain = admin.settings.chat_domain
        assert embed["loader_snippet"] == (
            f'<script src="https://{domain}/loader.js" data-bot="{bot["public_id"]}" async></script>'
        )
        assert embed["embed_url"] == f"https://{domain}/embed/{bot['public_id']}"

    async def test_logo_upload_is_stored_and_served_safely(self, admin: RealHarness) -> None:
        bot = (await admin.post("/bots", json={"name": "x"})).json()
        r = await admin.post(
            f"/bots/{bot['id']}/media",
            data={"kind": "logo"},
            files={"file": ("l.png", PNG, "image/png")},
        )
        assert r.status_code == 201, r.text
        media_id = r.json()["media_id"]
        async with admin.database.session() as s:
            row = await s.get(Media, __import__("uuid").UUID(media_id))
        assert row and row.mime == "image/png" and row.bytes == len(PNG) and len(row.sha256) == 64
        assert row.path.startswith(f"bots/{bot['id']}/") and ".." not in row.path
        assert (admin.settings.media_dir / row.path).read_bytes() == PNG
        served = await admin.get(f"/media/{media_id}")
        assert served.content == PNG and served.headers["content-type"] == "image/png"
        assert served.headers["x-content-type-options"] == "nosniff"
        # and it can be attached as the logo
        ok = await admin.patch(
            f"/bots/{bot['id']}", json={"config": {"look": {"logo_media_id": media_id}}}
        )
        assert ok.json()["config"]["look"]["logo_media_id"] == media_id

    async def test_media_edge_cases(self, admin: RealHarness) -> None:
        assert (await admin.get(f"/media/{uuid4()}")).status_code == 404
        r = await admin.post(
            f"/bots/{uuid4()}/media",
            data={"kind": "logo"},
            files={"file": ("l.png", PNG, "image/png")},
        )
        assert r.status_code == 404


class TestProviders:
    async def test_credentials_are_sealed_in_the_row(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        assert API_KEY not in str(provider)
        async with admin.database.session() as s:
            row = (await s.scalars(select(Provider))).one()
        assert API_KEY.encode() not in row.credentials
        box = admin.sealer
        assert API_KEY.encode() in box.open(row.credentials, b"providers:" + str(row.id).encode())
        with pytest.raises(DecryptionError):
            box.open(row.credentials, b"providers:" + str(uuid4()).encode())

    async def test_api_never_returns_the_key(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        listing = await admin.get("/providers")
        assert API_KEY not in listing.text
        assert listing.json()["items"][0]["credential_fields_set"] == ["api_key"]
        upd = await admin.patch(
            f"/providers/{provider['id']}", json={"credentials": {"api_key": "sk-new-ONE"}}
        )
        assert upd.status_code == 200 and "sk-new-ONE" not in upd.text
        async with admin.database.session() as s:
            row = (await s.scalars(select(Provider))).one()
        opened = admin.sealer.open(row.credentials, b"providers:" + str(row.id).encode())
        assert b"sk-new-ONE" in opened and API_KEY.encode() not in opened

    async def test_update_without_credentials_keeps_them(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        upd = await admin.patch(
            f"/providers/{provider['id']}", json={"name": "Renamed", "enabled": False}
        )
        assert upd.json()["name"] == "Renamed" and upd.json()["credentials_set"] is True
        assert upd.json()["enabled"] is False

    async def test_delete_is_blocked_while_a_bot_uses_it(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        ref = {"provider_id": provider["id"], "model_name": "m"}
        bot = (
            await admin.post(
                "/bots", json={"name": "x", "config": {"models": {"answer": ref, "judge": ref}}}
            )
        ).json()
        assert (await admin.delete(f"/providers/{provider['id']}")).status_code == 409
        await admin.patch(f"/bots/{bot['id']}", json={"config": {"models": None}})
        assert (await admin.delete(f"/providers/{provider['id']}")).status_code == 204
        assert (await admin.delete(f"/providers/{provider['id']}")).status_code == 404

    async def test_check_needs_the_model_layer(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        r = await admin.post(f"/providers/{provider['id']}/test")
        assert r.status_code == 503 and r.json()["error"]["code"] == "unavailable"
        assert (await admin.post(f"/providers/{uuid4()}/test")).status_code == 404

    async def test_unknown_provider(self, admin: RealHarness) -> None:
        assert (await admin.patch(f"/providers/{uuid4()}", json={"name": "x"})).status_code == 404


class TestPrices:
    BODY = {
        "provider_kind": "openai",
        "model_name": "gpt-x",
        "input_per_mtok": "0.15",
        "output_per_mtok": "0.6",
    }

    async def test_upsert_list_delete(self, admin: RealHarness) -> None:
        first = await admin.put("/prices", json=self.BODY)
        assert first.status_code == 200 and first.json()["source"] == "manual"
        assert first.json()["cache_read_per_mtok"] == "0.000000"
        again = await admin.put("/prices", json={**self.BODY, "input_per_mtok": "0.20"})
        assert (
            again.json()["id"] == first.json()["id"]
            and again.json()["input_per_mtok"] == "0.200000"
        )
        listing = (await admin.get("/prices?provider_kind=openai&q=GPT")).json()
        assert [p["model_name"] for p in listing["items"]] == ["gpt-x"]
        assert (await admin.get("/prices?q=nothing-like-this")).json()["items"] == []
        assert (await admin.delete(f"/prices/{first.json()['id']}")).status_code == 204
        assert (await admin.delete(f"/prices/{first.json()['id']}")).status_code == 404

    async def test_search_text_is_not_a_pattern(self, admin: RealHarness) -> None:
        await admin.put("/prices", json=self.BODY)
        assert (await admin.get("/prices?q=%25")).json()["items"] == []
        assert (await admin.get("/prices?q=_")).json()["items"] == []

    async def test_import_defaults_never_overwrites_manual_prices(self, admin: RealHarness) -> None:
        await admin.put("/prices", json=self.BODY)  # gpt-x, manual
        first = await admin.post("/prices/import-defaults")
        assert first.json() == {"added": 1, "updated": 0, "kept_manual": 1}
        second = await admin.post("/prices/import-defaults")
        assert second.json() == {"added": 0, "updated": 1, "kept_manual": 1}
        prices = {p["model_name"]: p for p in (await admin.get("/prices")).json()["items"]}
        assert (
            prices["gpt-x"]["input_per_mtok"] == "0.150000"
            and prices["gpt-x"]["source"] == "manual"
        )
        assert prices["gpt-y"]["source"] == "default"

    async def test_import_without_a_data_source_is_503(self, real: RealHarness) -> None:
        from scb_api.admin import AdminAppFactory
        from scb_api.admin.runtime import AdminRuntime

        runtime = AdminRuntime(real.settings, real.database, real.runtime._redis, real.clock)
        services = runtime.services()
        services.password_hasher = real.hasher
        real.app = AdminAppFactory(runtime.config(), services).build()
        await real.close()
        await real.open()
        await real.add_admin()
        await real.sign_in()
        assert (await real.post("/prices/import-defaults")).status_code == 503


class TestSettings:
    async def test_defaults_then_patch(self, admin: RealHarness) -> None:
        got = (await admin.get("/settings")).json()
        assert got["answer_mode"] == "single_pass" and got["gateway_policy"]["ban_at"] == 35
        assert got["test_spend_cap_usd"] == "1.00"
        env = got["environment"]
        assert env["chat_domain"] == admin.settings.chat_domain and env["master_key_set"] is True
        assert env[
            "turnstile_secret_set"
        ] is True and "1x0000000000000000000000000000000AA" not in str(got)
        patched = await admin.patch(
            "/settings",
            json={"gateway_policy": {"ban_at": 50, "warn_at": 5}, "test_spend_cap_usd": "2.5"},
        )
        assert patched.status_code == 200
        body = patched.json()
        assert body["gateway_policy"]["ban_at"] == 50 and body["gateway_policy"]["warn_at"] == 5
        assert body["gateway_policy"]["throttle_at"] == 20  # whole section replaced with defaults
        assert body["test_spend_cap_usd"] == "2.50" or body["test_spend_cap_usd"] == "2.5"
        assert body["answer_mode"] == "single_pass"
        assert (await admin.get("/settings")).json() == body

    async def test_signing_key_rotation(self, admin: RealHarness) -> None:
        from scb_core.crypto import SigningKeyRing

        ring = SigningKeyRing(admin.database, admin.sealer, admin.clock)  # type: ignore[arg-type]
        before = await ring.current()
        r = await admin.post("/settings/signing-keys/rotate")
        assert r.status_code == 200
        async with admin.database.session() as s:
            keys = list(await s.scalars(select(SigningKeyRecord)))
        active = [k for k in keys if k.retired_at is None]
        assert len(active) == 1 and active[0].kid != before.kid
        assert any(k.kid == before.kid and k.retired_at is not None for k in keys)
