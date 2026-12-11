from __future__ import annotations

import io
import os
import pwd
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from scb_api.cli import PrivilegeDrop, PrivilegeError, ScbApiCli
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
            ["serve", "public", "--migrate", "yes"],
            ["serve", "--migrate"],
            ["migrate", "--migrate"],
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
        # Longer than cloudflared's 90 s idle reuse, or idle connections end in a 502.
        assert seen["timeout_keep_alive"] > 90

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


@dataclass
class FakeSystem:
    """Stands in for the os calls PrivilegeDrop makes, so tests never chown or setuid."""

    uid: int = 10001
    gid: int = 10001
    euid: int = 0
    egid: int = 0
    user_exists: bool = True
    writable: bool = True
    switch_error: OSError | None = None
    chown_error: OSError | None = None
    switch_is_noop: bool = False
    calls: list[tuple[Any, ...]] = field(default_factory=list)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "geteuid", lambda: self.euid)
        monkeypatch.setattr(os, "getegid", lambda: self.egid)
        monkeypatch.setattr(pwd, "getpwnam", self.getpwnam)
        monkeypatch.setattr(os, "setgroups", lambda groups: self.switch("setgroups", groups))
        monkeypatch.setattr(os, "setgid", lambda gid: self.switch("setgid", gid))
        monkeypatch.setattr(os, "setuid", lambda uid: self.switch("setuid", uid))
        monkeypatch.setattr(os, "lchown", self.lchown)
        monkeypatch.setattr(os, "access", lambda path, mode: self.writable)
        monkeypatch.setenv("HOME", "/root")

    def getpwnam(self, name: str) -> pwd.struct_passwd:
        self.calls.append(("getpwnam", name))
        if not self.user_exists:
            raise KeyError(name)
        return pwd.struct_passwd((name, "x", self.uid, self.gid, "", "/home/app", "/bin/false"))

    def switch(self, name: str, value: Any) -> None:
        self.calls.append((name, value))
        if self.switch_error is not None:
            raise self.switch_error
        if self.switch_is_noop:
            return
        if name == "setgid":
            self.egid = value
        elif name == "setuid":
            self.euid = value

    def lchown(self, path: str, uid: int, gid: int) -> None:
        if self.chown_error is not None:
            raise self.chown_error
        self.calls.append(("lchown", path, uid, gid))

    def chowned(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "lchown"]

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def system(monkeypatch: pytest.MonkeyPatch) -> FakeSystem:
    fake = FakeSystem()
    fake.install(monkeypatch)
    return fake


@pytest.fixture
def media(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    (root / "bots" / "b_1").mkdir(parents=True)
    (root / "bots" / "b_1" / "logo.png").write_bytes(b"png")
    (root / "top.txt").write_text("x")
    return root


def drop(media: Path) -> tuple[PrivilegeDrop, io.StringIO]:
    err = io.StringIO()
    return PrivilegeDrop(media, err), err


class TestPrivilegeDrop:
    def test_not_root_touches_nothing(self, system: FakeSystem, media: Path) -> None:
        system.euid = 1000
        guard, err = drop(media)
        guard.apply()
        assert system.calls == []
        assert err.getvalue() == ""

    def test_root_chowns_media_then_switches_in_order(
        self, system: FakeSystem, media: Path
    ) -> None:
        guard, err = drop(media)
        guard.apply()
        assert sorted(system.chowned()) == sorted(
            [
                str(media),
                str(media / "bots"),
                str(media / "bots" / "b_1"),
                str(media / "bots" / "b_1" / "logo.png"),
                str(media / "top.txt"),
            ]
        )
        # Groups first, then gid, then uid: after setuid we could no longer change groups.
        switches = [name for name in system.names() if name.startswith("set")]
        assert switches == ["setgroups", "setgid", "setuid"]
        assert ("setgroups", []) in system.calls
        assert system.names().index("setuid") > max(
            i for i, name in enumerate(system.names()) if name == "lchown"
        )
        assert (system.euid, system.egid) == (10001, 10001)
        assert os.environ["HOME"] == "/home/app"
        assert err.getvalue() == ""

    def test_children_are_chowned_before_their_folder(
        self, system: FakeSystem, media: Path
    ) -> None:
        # Once a 0700 folder is no longer root's, root without DAC caps cannot enter it.
        guard, _ = drop(media)
        guard.apply()
        chowned = system.chowned()
        for path in chowned:
            parent = str(Path(path).parent)
            if parent in chowned:
                assert chowned.index(path) < chowned.index(parent)
        assert chowned[-1] == str(media)

    def test_entries_already_owned_are_left_alone(self, system: FakeSystem, media: Path) -> None:
        system.uid, system.gid = os.getuid(), os.getgid()
        guard, _ = drop(media)
        guard.apply()
        assert system.chowned() == []
        assert "setuid" in system.names()

    def test_symlinks_are_chowned_themselves_never_followed(
        self, system: FakeSystem, media: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret").write_text("do not touch")
        (media / "escape").symlink_to(outside, target_is_directory=True)
        (media / "file-link").symlink_to(outside / "secret")
        guard, _ = drop(media)
        guard.apply()
        chowned = system.chowned()
        assert str(media / "escape") in chowned
        assert str(media / "file-link") in chowned
        assert not any(path.startswith(str(outside)) for path in chowned)

    def test_missing_media_dir_is_created(self, system: FakeSystem, tmp_path: Path) -> None:
        media = tmp_path / "fresh" / "media"
        guard, _ = drop(media)
        guard.apply()
        assert media.is_dir()
        assert system.chowned() == [str(media)]

    def test_missing_app_user_refuses_to_run_as_root(self, system: FakeSystem, media: Path) -> None:
        system.user_exists = False
        guard, _ = drop(media)
        with pytest.raises(PrivilegeError, match="does not exist"):
            guard.apply()
        assert system.chowned() == []
        assert "setuid" not in system.names()

    def test_switch_without_capabilities_is_a_clear_error(
        self, system: FakeSystem, media: Path
    ) -> None:
        system.switch_error = PermissionError(1, "Operation not permitted")
        guard, _ = drop(media)
        with pytest.raises(PrivilegeError, match="SETUID and SETGID"):
            guard.apply()

    def test_a_switch_that_silently_does_nothing_is_caught(
        self, system: FakeSystem, media: Path
    ) -> None:
        system.switch_is_noop = True
        guard, _ = drop(media)
        with pytest.raises(PrivilegeError, match="still running as root"):
            guard.apply()

    def test_unwritable_media_names_the_host_fix(self, system: FakeSystem, media: Path) -> None:
        system.writable = False
        guard, _ = drop(media)
        with pytest.raises(PrivilegeError) as exc:
            guard.apply()
        assert "chown -R 10001:10001" in str(exc.value)
        assert "SCB_DATA_DIR" in str(exc.value)
        assert str(media) in str(exc.value)

    def test_chown_failures_warn_once_and_still_check_writability(
        self, system: FakeSystem, media: Path
    ) -> None:
        system.chown_error = PermissionError(1, "Operation not permitted")
        guard, err = drop(media)
        guard.apply()
        assert err.getvalue().count("warning") == 1
        assert "5 entries" in err.getvalue()

    def test_media_path_that_is_a_file_is_rejected(
        self, system: FakeSystem, tmp_path: Path
    ) -> None:
        not_a_dir = tmp_path / "media"
        not_a_dir.write_text("oops")
        guard, _ = drop(not_a_dir)
        with pytest.raises(PrivilegeError, match="cannot create"):
            guard.apply()
        assert "setuid" not in system.names()

    def test_media_under_a_file_is_rejected(self, system: FakeSystem, tmp_path: Path) -> None:
        blocker = tmp_path / "blocker"
        blocker.write_text("x")
        guard, _ = drop(blocker / "media")
        with pytest.raises(PrivilegeError, match="cannot create"):
            guard.apply()

    def test_path_with_odd_names(self, system: FakeSystem, tmp_path: Path) -> None:
        media = tmp_path / "me dia" / "ünï\u200b"
        media.mkdir(parents=True)
        (media / "--rf").write_text("x")
        (media / "\nnewline").write_text("x")
        guard, _ = drop(media)
        guard.apply()
        assert len(system.chowned()) == 3


class TestServeWithPrivilegesAndMigrations:
    @pytest.fixture
    def order(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        seen: list[str] = []
        monkeypatch.setattr(PrivilegeDrop, "apply", lambda self: seen.append("drop"))

        async def fake_migrate(self: ScbApiCli) -> int:
            seen.append("migrate")
            return 0

        monkeypatch.setattr(ScbApiCli, "_migrate", fake_migrate)
        monkeypatch.setattr(uvicorn, "run", lambda app, **k: seen.append("serve"))
        return seen

    def test_migrate_flag_runs_after_drop_and_before_serving(
        self, settings: AppSettings, order: list[str]
    ) -> None:
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "public", "--migrate") == 0
        assert order == ["drop", "migrate", "serve"]

    def test_without_the_flag_there_is_no_migration(
        self, settings: AppSettings, order: list[str]
    ) -> None:
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "public") == 0
        assert order == ["drop", "serve"]

    def test_flag_works_in_any_position(self, settings: AppSettings, order: list[str]) -> None:
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "--migrate", "public", "--port", "8081") == 0
        assert order == ["drop", "migrate", "serve"]

    def test_failed_privilege_drop_stops_before_migrating(
        self, settings: AppSettings, order: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse(self: PrivilegeDrop) -> None:
            raise PrivilegeError("media is not writable, chown 10001:10001")

        monkeypatch.setattr(PrivilegeDrop, "apply", refuse)
        cli, _, err = make_cli(settings)
        assert run_sync(cli, "serve", "admin", "--migrate") == 2
        assert order == []
        assert "chown 10001:10001" in err.getvalue()

    def test_migration_error_never_serves(
        self, settings: AppSettings, order: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def broken(self: ScbApiCli) -> int:
            raise ConnectionRefusedError("postgres is down")

        monkeypatch.setattr(ScbApiCli, "_migrate", broken)
        cli, _, _ = make_cli(settings)
        with pytest.raises(ConnectionRefusedError):
            run_sync(cli, "serve", "public", "--migrate")
        assert "serve" not in order

    def test_non_zero_migration_code_is_returned_without_serving(
        self, settings: AppSettings, order: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def unhappy(self: ScbApiCli) -> int:
            return 3

        monkeypatch.setattr(ScbApiCli, "_migrate", unhappy)
        cli, _, _ = make_cli(settings)
        assert run_sync(cli, "serve", "public", "--migrate") == 3
        assert order == ["drop"]

    def test_real_drop_as_non_root_is_a_no_op(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        monkeypatch.setattr(os, "lchown", lambda *a: pytest.fail("must not chown"))
        monkeypatch.setattr(os, "setuid", lambda *a: pytest.fail("must not setuid"))
        monkeypatch.setattr(uvicorn, "run", lambda app, **k: None)
        cli, _, err = make_cli(settings)
        assert run_sync(cli, "serve", "public") == 0
        assert err.getvalue() == ""

    def test_root_without_app_user_exits_2_and_never_serves(
        self, settings: AppSettings, system: FakeSystem, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        system.user_exists = False
        monkeypatch.setattr(uvicorn, "run", lambda *a, **k: pytest.fail("should not serve"))
        cli, _, err = make_cli(settings)
        assert run_sync(cli, "serve", "admin", "--migrate") == 2
        assert "refusing to serve as root" in err.getvalue()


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

    def test_standalone_migrate_command_still_works(
        self, settings: AppSettings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from scb_core.db import MigrationRunner

        urls: list[str] = []

        async def fake_upgrade(self: MigrationRunner, url: str) -> None:
            urls.append(url)

        monkeypatch.setattr(MigrationRunner, "upgrade_head", fake_upgrade)
        monkeypatch.setattr(PrivilegeDrop, "apply", lambda self: pytest.fail("not for migrate"))
        cli, out, _ = make_cli(settings)
        assert run_sync(cli, "migrate") == 0
        assert urls == [settings.database_url]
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
