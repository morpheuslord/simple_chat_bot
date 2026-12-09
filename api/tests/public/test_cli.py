from __future__ import annotations

import io
from typing import Any

import httpx
import pytest
import uvicorn
from scb_api.cli import ScbApiCli
from scb_core.bots import BotRepository
from scb_core.db import Database
from scb_core.settings import AppSettings


def make_cli(settings: AppSettings) -> tuple[ScbApiCli, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    return ScbApiCli(lambda: settings, out, err), out, err


def run_sync(cli: ScbApiCli, *argv: str) -> int:
    return cli.run(list(argv))


class TestArguments:
    @pytest.mark.parametrize(
        "argv",
        [
            [],
            ["nonsense"],
            ["serve"],
            ["serve", "worker"],
            ["serve", "public", "--port", "eighty"],
            ["bots"],
            ["bots", "create"],
            ["bots", "create", "--name", "x"],
            ["healthcheck", "--port", "-"],
        ],
    )
    def test_bad_arguments_exit_2(self, settings: AppSettings, argv: list[str]) -> None:
        cli, _, _ = make_cli(settings)
        with pytest.raises(SystemExit) as exc:
            cli.run(argv)
        assert exc.value.code == 2


class TestServe:
    def test_public_runs_uvicorn_without_access_logs(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def fake_run(app: object, **kwargs: Any) -> None:
            seen.update(kwargs, app=app)

        monkeypatch.setattr(uvicorn, "run", fake_run)
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "public", "--host", "0.0.0.0", "--port", "8080") == 0  # noqa: S104
        assert seen["host"] == "0.0.0.0"  # noqa: S104
        assert seen["port"] == 8080
        assert seen["access_log"] is False
        assert seen["server_header"] is False
        assert seen["proxy_headers"] is False

    def test_admin_missing_is_a_clean_error(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import importlib

        real = importlib.import_module

        def fake_import(name: str, package: str | None = None) -> object:
            if name == "scb_api.admin":
                raise ImportError(name)
            return real(name, package)

        monkeypatch.setattr(importlib, "import_module", fake_import)
        monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("should not serve"))
        cli, _, err = make_cli(settings)
        assert run_sync(cli, "serve", "admin") == 2
        assert "admin" in err.getvalue()

    def test_admin_is_loaded_lazily(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import importlib
        import types

        admin = types.ModuleType("scb_api.admin")
        admin.create_admin_app = lambda s: "admin-app"  # type: ignore[attr-defined]
        real = importlib.import_module
        monkeypatch.setattr(
            importlib,
            "import_module",
            lambda name, package=None: admin if name == "scb_api.admin" else real(name, package),
        )
        seen: list[object] = []
        monkeypatch.setattr(uvicorn, "run", lambda app, **k: seen.append(app))
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "admin", "--port", "8081") == 0
        assert seen == ["admin-app"]


class TestHealthcheck:
    @pytest.mark.parametrize(("status", "code"), [(200, 0), (503, 1), (404, 1), (500, 1)])
    def test_status_maps_to_exit_code(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch, status: int, code: int
    ) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        def fake_get(url: str, **kwargs: Any) -> httpx.Response:
            calls.append((url, kwargs))
            return httpx.Response(status)

        monkeypatch.setattr(httpx, "get", fake_get)
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "healthcheck", "--port", "8080") == code
        assert calls[0][0] == "http://127.0.0.1:8080/healthz"
        assert "headers" not in calls[0][1]

    def test_nothing_listening(self, settings: AppSettings) -> None:
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "healthcheck", "--port", "1") == 1


class TestDatabaseCommands:
    async def test_migrate_is_idempotent(self, settings: AppSettings, database: Database) -> None:
        cli, out, _ = make_cli(settings)
        assert await cli._migrate() == 0
        assert "up to date" in out.getvalue()

    async def test_bots_create_prints_public_id(
        self, settings: AppSettings, database: Database
    ) -> None:
        cli, out, _ = make_cli(settings)
        code = await cli._create_bot("Docs bot", ["https://www.example.com", "https://*.ex.com"])
        assert code == 0
        public_id = out.getvalue().strip()
        bot = await BotRepository(database).get_public(public_id)
        assert bot is not None and bot.name == "Docs bot"
        assert bot.allowed_origins == ["https://www.example.com", "https://*.ex.com"]

    @pytest.mark.parametrize(
        ("name", "origins"),
        [
            ("Bot", ["http://evil.example.com"]),
            ("Bot", ["https://www.example.com/path"]),
            ("Bot", ["javascript:alert(1)"]),
            ("", ["https://www.example.com"]),
            ("\x00", ["https://www.example.com"]),
        ],
    )
    async def test_bots_create_rejects_bad_input(
        self, settings: AppSettings, database: Database, name: str, origins: list[str]
    ) -> None:
        cli, out, err = make_cli(settings)
        assert await cli._create_bot(name, origins) == 2
        assert out.getvalue() == ""
        assert "cannot create bot" in err.getvalue()
        assert await BotRepository(database).list() == []


class TestConfigErrors:
    def test_settings_errors_never_print_secrets(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("APP_MASTER_KEY", "definitely-not-base64-super-secret")
        monkeypatch.setenv("DATABASE_URL", "mysql://nope")
        monkeypatch.setenv("REDIS_URL", "redis://localhost:1/0")
        monkeypatch.setenv("CHAT_DOMAIN", "chat.example.com")
        out, err = io.StringIO(), io.StringIO()
        cli = ScbApiCli(lambda: AppSettings(), out, err)
        assert cli.run(["migrate"]) == 2
        assert "super-secret" not in err.getvalue()
        assert "configuration error" in err.getvalue()
