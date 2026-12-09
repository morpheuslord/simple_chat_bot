"""The ``scb-api`` command: serve, migrate, healthcheck and bot setup."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
from collections.abc import Callable, Sequence
from typing import TextIO

import httpx
from pydantic import ValidationError
from scb_core.settings import AppSettings, get_settings


class ScbApiCli:
    """Parses arguments and runs one command. Returns a process exit code."""

    ROLES = ("public", "admin")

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

        commands.add_parser("migrate", help="upgrade the database to the latest schema")

        health = commands.add_parser("healthcheck", help="exit 0 when the local app is healthy")
        health.add_argument("--port", type=int, default=8080)
        health.add_argument("--host", default="127.0.0.1")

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
                return self._serve(args.role, args.host, args.port)
            if args.command == "migrate":
                return asyncio.run(self._migrate())
            if args.command == "healthcheck":
                return self._healthcheck(args.host, args.port)
            return asyncio.run(self._create_bot(args.name, args.origins))
        except ValidationError as exc:
            # Settings errors hide their input values, so this never prints a secret.
            self._err.write(f"configuration error: {exc.error_count()} problem(s)\n")
            for error in exc.errors(include_input=False, include_url=False):
                where = ".".join(str(part) for part in error["loc"]) or "settings"
                self._err.write(f"  {where}: {error['msg']}\n")
            return 2

    def _serve(self, role: str, host: str, port: int) -> int:
        import uvicorn

        settings = self._settings()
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
