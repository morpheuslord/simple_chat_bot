# ruff: noqa: E501, RUF012
"""Bots, media, providers, prices and settings on the real stack."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from scb_core.bots import ModelRef
from scb_core.crypto import DecryptionError
from scb_core.db.models import Media, Provider, SigningKeyRecord
from scb_core.llm import ModelCallLimits, ModelFactory, ProviderStore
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

    async def test_models_that_always_think_are_refused(self, admin: RealHarness) -> None:
        """Single-pass capability comes from ModelFactory.describe on the real model classes."""
        admin.services.bots._factory = ModelFactory(  # type: ignore[attr-defined]
            ProviderStore(admin.database, admin.seeder.sealer)
        )
        provider = await make_provider(admin)
        quick = {"provider_id": provider["id"], "model_name": "gpt-4.1-mini"}
        thinker = {"provider_id": provider["id"], "model_name": "o3"}
        bot = (await admin.post("/bots", json={"name": "x"})).json()
        ok = await admin.patch(
            f"/bots/{bot['id']}", json={"config": {"models": {"answer": quick, "judge": quick}}}
        )
        assert ok.status_code == 200, ok.text
        bad = await admin.patch(
            f"/bots/{bot['id']}",
            json={"config": {"models": {"answer": quick, "judge": thinker, "fallback": thinker}}},
        )
        assert bad.status_code == 422
        paths = {f["path"] for f in bad.json()["error"]["fields"]}
        assert paths == {"config.models.judge", "config.models.fallback"}
        # A disabled provider can't be described; saving is still allowed.
        await admin.patch(f"/providers/{provider['id']}", json={"enabled": False})
        later = await admin.patch(
            f"/bots/{bot['id']}", json={"config": {"models": {"answer": thinker, "judge": quick}}}
        )
        assert later.status_code == 200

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

    async def test_check_makes_one_call_through_the_model_factory(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        r = await admin.post(f"/providers/{provider['id']}/test")
        assert r.status_code == 200, r.text
        # No bot uses it yet, so the provider kind's small default model is tried.
        assert r.json()["ok"] is True and r.json()["detail"] == "gpt-4.1-nano", r.text
        assert admin.script.model.calls == 1
        ref = {"provider_id": provider["id"], "model_name": "gpt-4.1-mini"}
        await admin.post(
            "/bots", json={"name": "x", "config": {"models": {"answer": ref, "judge": ref}}}
        )
        assert (await admin.post(f"/providers/{provider['id']}/test")).json()[
            "detail"
        ] == "gpt-4.1-mini"
        assert (await admin.post(f"/providers/{uuid4()}/test")).status_code == 404

    async def test_check_failures_are_short_and_secret_free(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        admin.script.model.error = ConnectionError(f"401 for key {API_KEY}")
        r = await admin.post(f"/providers/{provider['id']}/test")
        assert r.status_code == 200
        assert r.json()["ok"] is False and r.json()["detail"] == "gpt-4.1-nano: ConnectionError"
        assert API_KEY not in r.text
        await admin.patch(f"/providers/{provider['id']}", json={"enabled": False})
        off = (await admin.post(f"/providers/{provider['id']}/test")).json()
        assert off["ok"] is False and off["latency_ms"] == 0
        custom = await make_provider(
            admin, kind="openai_compatible", base_url="https://llm.test/v1", credentials={}
        )
        none = (await admin.post(f"/providers/{custom['id']}/test")).json()
        assert none == {
            "ok": False,
            "latency_ms": 0,
            "detail": "Choose a model for this provider on a bot first.",
        }

    @pytest.mark.parametrize(
        ("body", "native"),
        [
            ({"kind": "openai", "credentials": {"api_key": API_KEY}}, "OpenAIResponsesModel"),
            ({"kind": "anthropic", "credentials": {"api_key": API_KEY}}, "AnthropicModel"),
            (
                {
                    "kind": "bedrock",
                    "credentials": {
                        "access_key_id": "AKIDEXAMPLE",
                        "secret_access_key": API_KEY,
                        "region": "eu-west-1",
                        "session_token": "tok",
                    },
                },
                "BedrockConverseModel",
            ),
            (
                {"kind": "ollama", "base_url": "http://ollama.test:11434/v1", "credentials": {}},
                "OllamaModel",
            ),
        ],
    )
    async def test_a_provider_created_here_is_usable_by_the_model_factory(
        self, admin: RealHarness, body: dict[str, Any], native: str
    ) -> None:
        """One sealer, one format: what the admin API writes, ModelFactory reads."""
        provider = await make_provider(admin, **body)
        store = ProviderStore(admin.database, admin.seeder.sealer)
        config = await store.get(UUID(provider["id"]))
        assert config is not None and config.kind.value == body["kind"]
        assert config.credentials.field_names() == sorted(body["credentials"])
        if "api_key" in body["credentials"]:
            assert config.credentials.api_key is not None
            assert config.credentials.api_key.get_secret_value() == API_KEY
        if body["kind"] == "bedrock":
            assert config.credentials.access_key_id == "AKIDEXAMPLE"
            assert config.credentials.secret_access_key is not None
            assert config.credentials.secret_access_key.get_secret_value() == API_KEY
        ref = ModelRef(provider_id=UUID(provider["id"]), model_name="some-model")
        built = await ModelFactory(store).build(ref, ModelCallLimits(), require_single_pass=False)
        assert type(built.model).__name__ == native

    async def test_credentials_sealed_for_another_row_do_not_open(self, admin: RealHarness) -> None:
        first = await make_provider(admin)
        second = await make_provider(admin, name="Other")
        async with admin.database.session() as s:
            rows = {str(r.id): r for r in await s.scalars(select(Provider))}
            rows[second["id"]].credentials = rows[first["id"]].credentials
            await s.commit()
        store = ProviderStore(admin.database, admin.seeder.sealer)
        assert await store.get(UUID(second["id"])) is None
        listing = (await admin.get("/providers")).json()["items"]
        moved = next(p for p in listing if p["id"] == second["id"])
        assert moved["credentials_set"] is False and moved["credential_fields_set"] == []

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

    async def test_import_from_the_real_price_catalog(self, real: RealHarness) -> None:
        """Without a stand-in, import-defaults reads the bundled genai-prices data
        (nothing has been downloaded into the catalog store yet)."""
        from scb_api.admin import AdminAppFactory
        from scb_api.admin.runtime import AdminRuntime, Integrations
        from scb_core.pipeline.assembly import AnswerPipelineAssembly

        shared = real.integrations.assembly
        assert shared is not None
        assembly = AnswerPipelineAssembly(
            real.settings,
            real.database,
            real.runtime._redis,
            real.clock,
            embedder=shared.embedder,
            factory=shared.factory,
        )
        integrations = Integrations(assembly=assembly, ingestion_queue=real.queue)
        runtime = AdminRuntime(
            real.settings, real.database, real.runtime._redis, real.clock, integrations
        )
        services = runtime.services()
        services.password_hasher = real.hasher
        real.app = AdminAppFactory(runtime.config(), services).build()
        await real.close()
        await real.open()
        await real.add_admin()
        await real.sign_in()
        manual = {**self.BODY, "model_name": "gpt-4o-mini"}
        await real.put("/prices", json=manual)
        imported = (await real.post("/prices/import-defaults")).json()
        assert imported["added"] > 50 and imported["kept_manual"] == 1
        listing = (await real.get("/prices?q=gpt-4o-mini&provider_kind=openai")).json()["items"]
        kept = next(p for p in listing if p["model_name"] == "gpt-4o-mini")
        assert kept["source"] == "manual" and kept["input_per_mtok"] == "0.150000"
        claude = (await real.get("/prices?provider_kind=anthropic")).json()["items"]
        assert claude and all(p["source"] == "default" for p in claude)


class TestPriceCatalog:
    """Automatic prices: source labels, revert, suggestions, refresh, models in use."""

    async def test_status_and_offline_refresh_keep_the_catalog(self, admin: RealHarness) -> None:
        status = (await admin.get("/prices/catalog")).json()
        assert status["auto_update"] is True and status["models"] == 2
        assert status["origin"] == "bundled" and status["last_error"] is None
        refreshed = await admin.post("/prices/catalog/refresh")
        assert refreshed.status_code == 200
        out = refreshed.json()
        assert "ConnectError" in out["last_error"] and out["models"] == 2

    async def test_revert_to_auto(self, admin: RealHarness) -> None:
        manual = await admin.put("/prices", json={**TestPrices.BODY, "input_per_mtok": "9"})
        reverted = await admin.post(f"/prices/{manual.json()['id']}/revert")
        assert reverted.json()["source"] == "default"
        assert reverted.json()["input_per_mtok"] == "1.000000"
        unknown = await admin.put("/prices", json={**TestPrices.BODY, "model_name": "zz-local"})
        assert (await admin.post(f"/prices/{unknown.json()['id']}/revert")).status_code == 409
        assert (await admin.post(f"/prices/{uuid4()}/revert")).status_code == 404

    async def test_suggestions_come_from_the_catalog(self, admin: RealHarness) -> None:
        names = (await admin.get("/prices/catalog/models?q=GPT-Y")).json()["items"]
        assert [n["model_name"] for n in names] == ["gpt-y"]
        none = (await admin.get("/prices/catalog/models?provider_kind=anthropic")).json()
        assert none["items"] == []

    async def test_models_in_use_show_auto_manual_and_missing(self, admin: RealHarness) -> None:
        provider = await make_provider(admin)
        refs = {
            "answer": {"provider_id": provider["id"], "model_name": "gpt-x"},
            "judge": {"provider_id": provider["id"], "model_name": "gpt-mystery"},
            "fallback": {"provider_id": provider["id"], "model_name": "gpt-y"},
        }
        bot = (await admin.post("/bots", json={"name": "Sales"})).json()
        await admin.patch(f"/bots/{bot['id']}", json={"config": {"models": refs}})
        await admin.put("/prices", json={**TestPrices.BODY, "model_name": "gpt-y"})
        rows = {r["model_name"]: r for r in (await admin.get("/prices/in-use")).json()["items"]}
        assert rows["gpt-x"]["state"] == "auto" and rows["gpt-x"]["input_per_mtok"] == "1"
        assert rows["gpt-y"]["state"] == "manual" and rows["gpt-y"]["price_id"]
        assert rows["gpt-mystery"]["state"] == "missing"
        assert rows["gpt-mystery"]["input_per_mtok"] is None
        assert rows["gpt-x"]["bots"] == ["Sales"]

    async def test_auto_update_setting_round_trips(self, admin: RealHarness) -> None:
        assert (await admin.get("/settings")).json()["auto_price_updates"] is True
        off = await admin.patch("/settings", json={"auto_price_updates": False})
        assert off.json()["auto_price_updates"] is False
        assert (await admin.get("/prices/catalog")).json()["auto_update"] is False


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
