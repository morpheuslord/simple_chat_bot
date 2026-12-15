"""The ``scb-api`` command: serve, migrate, healthcheck, bot setup and the console tunnel."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import pwd
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

import httpx
from pydantic import ValidationError
from scb_core.settings import AppSettings, get_settings


class PrivilegeError(RuntimeError):
    """The container cannot safely become the app user. The message says why."""


class PrivilegeDrop:
    """Lets a container started as root hand MEDIA_DIR to the app user, then become it.

    Host bind mounts arrive owned by root, so the app could not write uploads.
    Started as root, we chown only what the app user does not already own (the
    way the official redis image does), then give up root for good. Started as
    anyone else, this does nothing.
    """

    USER = "app"

    def __init__(self, media_dir: Path, err: TextIO, user: str = USER) -> None:
        self._media_dir = media_dir
        self._err = err
        self._user = user

    def apply(self) -> None:
        if os.geteuid() != 0:
            return
        try:
            account = pwd.getpwnam(self._user)
        except KeyError:
            raise PrivilegeError(
                f"started as root but user {self._user!r} does not exist in this image; "
                "refusing to serve as root"
            ) from None
        uid, gid = account.pw_uid, account.pw_gid
        self._claim_media(uid, gid)
        try:
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)
        except OSError as exc:
            raise PrivilegeError(
                f"cannot switch to user {self._user!r} ({exc.strerror}); "
                "the container needs the SETUID and SETGID capabilities"
            ) from None
        if os.geteuid() == 0 or os.getegid() == 0:
            raise PrivilegeError("still running as root after the switch; refusing to serve")
        os.environ["HOME"] = account.pw_dir
        if not (self._media_dir.is_dir() and os.access(self._media_dir, os.W_OK | os.X_OK)):
            raise PrivilegeError(
                f"{self._media_dir} is not writable by {self._user} ({uid}:{gid}). "
                f"On the host run: chown -R {uid}:{gid} "
                '"$SCB_DATA_DIR/media" (SCB_DATA_DIR is set in .env)'
            )

    def _claim_media(self, uid: int, gid: int) -> None:
        """Chown every entry not already owned by uid:gid. Symlinks are never followed.

        Children go before their folder: our capabilities do not include reading
        a 0700 folder once it belongs to someone else.
        """
        try:
            self._media_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PrivilegeError(f"cannot create {self._media_dir}: {exc.strerror}") from None
        failed = 0
        entries: list[str] = []
        for parent, dirs, files in os.walk(self._media_dir, topdown=False, followlinks=False):
            entries.extend(os.path.join(parent, name) for name in (*dirs, *files))
        entries.append(str(self._media_dir))
        for entry in entries:
            try:
                status = os.lstat(entry)
                if (status.st_uid, status.st_gid) != (uid, gid):
                    os.lchown(entry, uid, gid)
            except OSError:
                failed += 1
        if failed:
            self._err.write(
                f"warning: could not hand {failed} entr{'y' if failed == 1 else 'ies'} "
                f"under {self._media_dir} to {self._user}\n"
            )


class ScbApiCli:
    """Parses arguments and runs one command. Returns a process exit code."""

    ROLES = ("public", "admin")
    # Idle connections stay open longer than cloudflared keeps them (90 s by default).
    # With uvicorn's default of 5 s the app closes a connection that cloudflared is
    # about to reuse, and the visitor sees an occasional 502 Bad Gateway.
    KEEP_ALIVE_S = 120

    def __init__(
        self,
        settings: Callable[[], AppSettings] = get_settings,
        out: TextIO = sys.stdout,
        err: TextIO = sys.stderr,
    ) -> None:
        self._settings = settings
        self._out = out
        self._err = err

    def parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(prog="scb-api")
        commands = parser.add_subparsers(dest="command", required=True)

        serve = commands.add_parser("serve", help="run the public or admin app")
        serve.add_argument("role", choices=self.ROLES)
        serve.add_argument("--host", default="127.0.0.1")
        serve.add_argument("--port", type=int, default=8080)
        serve.add_argument(
            "--migrate", action="store_true", help="upgrade the database before serving"
        )

        commands.add_parser("migrate", help="upgrade the database to the latest schema")

        health = commands.add_parser("healthcheck", help="exit 0 when the local app is healthy")
        health.add_argument("--port", type=int, default=8080)
        health.add_argument("--host", default="127.0.0.1")

        commands.add_parser(
            "console-tunnel",
            help="run cloudflared for the console's own domain while remote access is on",
        )

        bots = commands.add_parser("bots", help="manage bots")
        bot_commands = bots.add_subparsers(dest="bot_command", required=True)
        create = bot_commands.add_parser("create", help="create a bot and print its public id")
        create.add_argument("--name", required=True)
        create.add_argument("--origin", action="append", required=True, dest="origins")
        return parser

    def run(self, argv: Sequence[str]) -> int:
        args = self.parser().parse_args(list(argv))
        try:
            if args.command == "serve":
                return self._serve(args.role, args.host, args.port, args.migrate)
            if args.command == "migrate":
                return asyncio.run(self._migrate())
            if args.command == "healthcheck":
                return self._healthcheck(args.host, args.port)
            if args.command == "console-tunnel":
                return asyncio.run(self._console_tunnel())
            return asyncio.run(self._create_bot(args.name, args.origins))
        except ValidationError as exc:
            # Settings errors hide their input values, so this never prints a secret.
            self._err.write(f"configuration error: {exc.error_count()} problem(s)\n")
            for error in exc.errors(include_input=False, include_url=False):
                where = ".".join(str(part) for part in error["loc"]) or "settings"
                self._err.write(f"  {where}: {error['msg']}\n")
            return 2

    def _serve(self, role: str, host: str, port: int, migrate: bool = False) -> int:
        import uvicorn

        settings = self._settings()
        # Root is only for fixing media ownership; it is gone before any DB or network work.
        try:
            PrivilegeDrop(settings.media_dir, self._err).apply()
        except PrivilegeError as exc:
            self._err.write(f"{exc}\n")
            return 2
        if migrate:
            code = asyncio.run(self._migrate())
            if code != 0:
                return code
        if role == "public":
            from scb_api.public.app import create_public_app

            app = create_public_app(settings)
        else:
            try:
                admin = importlib.import_module("scb_api.admin")
            except ImportError:
                self._err.write("the admin app is not installed in this build\n")
                return 2
            app = admin.create_admin_app(settings)
        # Access logs would record media signatures in query strings, so they stay off.
        uvicorn.run(
            app,
            host=host,
            port=port,
            access_log=False,
            server_header=False,
            proxy_headers=False,
            timeout_keep_alive=self.KEEP_ALIVE_S,
        )
        return 0

    async def _migrate(self) -> int:
        from scb_core.db import MigrationRunner

        await MigrationRunner().upgrade_head(self._settings().database_url)
        self._out.write("database is up to date\n")
        return 0

    def _healthcheck(self, host: str, port: int) -> int:
        try:
            response = httpx.get(f"http://{host}:{port}/healthz", timeout=3.0)
        except httpx.HTTPError:
            return 1
        return 0 if response.status_code == 200 else 1

    async def _console_tunnel(self, stop: asyncio.Event | None = None) -> int:
        """Supervise cloudflared for the console until SIGTERM or SIGINT (or `stop`)."""
        from scb_core.clock import Clock
        from scb_core.crypto import KeyDerivation, SecretBox
        from scb_core.db import Database
        from scb_core.redis_store import RedisStore

        from scb_api.admin.services.remote_access import (
            CloudflaredLauncher,
            CloudflaredReadiness,
            ConsoleTunnelSupervisor,
            RedisConnectorStatus,
            SqlRemoteAccessStore,
        )

        settings = self._settings()
        stop = stop or asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        database = Database(settings.database_url)
        redis = RedisStore(settings.redis_url)
        supervisor = ConsoleTunnelSupervisor(
            SqlRemoteAccessStore(database),
            SecretBox.from_key_derivation(KeyDerivation.from_settings(settings)),
            RedisConnectorStatus(redis),
            CloudflaredLauncher(settings.cloudflared_path),
            CloudflaredReadiness(),
            Clock(),
            env_domain=settings.console_domain,
            env_token=settings.console_tunnel_token,
            poll_s=settings.console_tunnel_poll_s,
        )
        self._out.write("console tunnel supervisor started\n")
        self._out.flush()
        try:
            await supervisor.run(stop)
        finally:
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.remove_signal_handler(sig)
            await redis.close()
            await database.dispose()
        self._out.write("console tunnel supervisor stopped\n")
        return 0

    async def _create_bot(self, name: str, origins: list[str]) -> int:
        from scb_core.bots import BotConfig, BotRepository, InvalidOrigin
        from scb_core.db import Database

        database = Database(self._settings().database_url)
        try:
            bot = await BotRepository(database).create(name, origins, BotConfig())
        except (InvalidOrigin, ValidationError) as exc:
            self._err.write(f"cannot create bot: {exc}\n")
            return 2
        finally:
            await database.dispose()
        self._out.write(f"{bot.public_id}\n")
        return 0


def main() -> None:
    sys.exit(ScbApiCli().run(sys.argv[1:]))
