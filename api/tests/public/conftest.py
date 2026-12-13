"""The real public app on real Postgres and Redis.

Only two things are stand-ins: Cloudflare's siteverify (an httpx mock
transport) and, by default, the answer pipeline (a scripted responder; tests
that want the real pipeline set `responder.delegate`).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic_ai import Embedder
from scb_api.public.app import PublicAppFactory
from scb_api.public.responder import ChatReply, ChatTurn, PlaceholderResponder, Responder
from scb_core.abuse import ActiveBan, ClientIdentity, IdentityResolver, ScoreKeeper
from scb_core.bots import BotConfig, BotRepository, BotView
from scb_core.clock import FrozenClock
from scb_core.crypto import KeyDerivation, SecretBox, SignedTokenCodec, SigningKeyRing
from scb_core.db import Database
from scb_core.db.enums import RequestKind
from scb_core.db.models import RequestRecord
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.redis_store import RedisStore
from scb_core.settings import AppSettings
from scb_core.testing import BotFactory, HashEmbeddingModel, RowSeeder
from sqlalchemy import select

HOST_PAGE = "https://www.example.com/pricing?x=1"
VISITOR_IP = "203.0.113.50"
UA = "Mozilla/5.0 (test)"


class ScriptedResponder:
    """Replies with whatever the test queued, else the placeholder."""

    def __init__(self) -> None:
        self.queue: list[ChatReply | Exception] = []
        self.turns: list[ChatTurn] = []
        # Set to a real responder (the answer pipeline) for end-to-end tests.
        self.delegate: Responder | None = None

    async def respond(self, turn: ChatTurn) -> ChatReply:
        self.turns.append(turn)
        if self.delegate is not None:
            return await self.delegate.respond(turn)
        if self.queue:
            item = self.queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return await PlaceholderResponder().respond(turn)


class TurnstileStub:
    """Mock siteverify: a token ``solved:<nonce>`` comes back with that cdata."""

    def __init__(self, hostname: str) -> None:
        self.hostname = hostname
        self.mode = "pass"
        self.override: dict[str, Any] = {}
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.content.decode())
        if self.mode == "down":
            return httpx.Response(503)
        if self.mode == "timeout":
            raise httpx.ConnectTimeout("down", request=request)
        token = dict(httpx.QueryParams(request.content.decode()))["response"]
        body = {
            "success": True,
            "hostname": self.hostname,
            "action": "chat",
            "cdata": token.removeprefix("solved:"),
            "error-codes": [],
        } | self.override
        return httpx.Response(200, content=json.dumps(body).encode())


@dataclass
class Harness:
    client: httpx.AsyncClient
    app: FastAPI
    factory: PublicAppFactory
    settings: AppSettings
    clock: FrozenClock
    store: RedisStore
    database: Database
    bot: BotView
    responder: ScriptedResponder
    turnstile: TurnstileStub
    identities: IdentityResolver
    static_dir: Path
    embedding_model: HashEmbeddingModel = field(default_factory=HashEmbeddingModel)
    ip: str = VISITOR_IP
    ua: str = UA

    @property
    def embedder(self) -> KnowledgeEmbedder:
        return KnowledgeEmbedder(Embedder(self.embedding_model))

    @property
    def chat_origin(self) -> str:
        return f"https://{self.settings.chat_domain}"

    # -- bots -------------------------------------------------------------

    async def update_bot(self, **changes: Any) -> BotView:
        self.bot = await BotRepository(self.database).update(self.bot.id, **changes)
        return self.bot

    async def configure(self, change: Callable[[BotConfig], None]) -> BotView:
        config = self.bot.config.model_copy(deep=True)
        change(config)
        return await self.update_bot(config=config)

    def codec(self) -> SignedTokenCodec:
        """A codec sharing the app's signing keys (another process, same install)."""
        box = SecretBox.from_key_derivation(KeyDerivation.from_settings(self.settings))
        return SignedTokenCodec(SigningKeyRing(self.database, box, self.clock), self.clock)

    # -- visitor state ----------------------------------------------------

    def identity(self) -> ClientIdentity:
        return self.identities.resolve([self.ip], self.ua)

    async def score(self) -> float:
        return await ScoreKeeper(self.store, self.clock).current(self.identity().ip_hash)

    async def ban(self) -> ActiveBan | None:
        return await self.factory.bans.check(self.identity(), self.bot)

    async def exempt(self, network: str) -> None:
        await self.factory.exemptions.add(network, "test")

    @property
    def seeder(self) -> RowSeeder:
        """Writes knowledge rows and providers as the worker and admin API would."""
        return RowSeeder(self.database, self.settings, self.embedder)

    async def knowledge_image(self, **kwargs: Any) -> uuid.UUID:
        """A knowledge image of this bot (see `RowSeeder.image`)."""
        return await self.seeder.image(self.bot.id, **kwargs)

    # -- request log ------------------------------------------------------

    async def rows(self, kind: RequestKind) -> list[RequestRecord]:
        async with self.database.session() as session:
            found = await session.scalars(
                select(RequestRecord).where(RequestRecord.kind == kind).order_by(RequestRecord.id)
            )
            return list(found)

    async def security_rows(self) -> list[RequestRecord]:
        return await self.rows(RequestKind.SECURITY)

    async def chat_rows(self) -> list[RequestRecord]:
        return await self.rows(RequestKind.CHAT)

    async def reasons(self) -> list[str]:
        return [str(row.details["reason"]) for row in await self.security_rows()]

    # -- requests ---------------------------------------------------------

    def headers(self, **extra: str) -> dict[str, str]:
        return {"cf-connecting-ip": self.ip, "user-agent": self.ua} | extra

    @staticmethod
    def raw_headers(headers: dict[str, str], name: str, value: bytes) -> list[tuple[bytes, bytes]]:
        """Headers as raw bytes plus one extra header whose value may be any bytes."""
        return [(k.encode(), v.encode()) for k, v in headers.items()] + [(name.encode(), value)]

    def api_headers(self, **extra: str) -> dict[str, str]:
        return self.headers(origin=self.chat_origin, **{"sec-fetch-site": "same-origin"}, **extra)

    async def embed(self, public_id: str | None = None, **extra: str) -> httpx.Response:
        headers = self.headers(referer=HOST_PAGE, **{"sec-fetch-dest": "iframe"}) | extra
        return await self.client.get(f"/embed/{public_id or self.bot.public_id}", headers=headers)

    @staticmethod
    def config_of(response: httpx.Response) -> dict[str, Any]:
        match = re.search(
            r'<script type="application/json" id="scb-config">(.*?)</script>', response.text
        )
        assert match, response.text
        data: dict[str, Any] = json.loads(match.group(1))
        return data

    async def ticket(self) -> str:
        return str(self.config_of(await self.embed())["ticket"])

    async def post(self, path: str, body: Any, **extra: str) -> httpx.Response:
        return await self.client.post(
            path,
            content=json.dumps(body).encode(),
            headers=self.api_headers(**{"content-type": "application/json"}, **extra),
        )

    async def challenge(self, ticket: str | None = None) -> httpx.Response:
        return await self.post("/v1/session/challenge", {"ticket": ticket or await self.ticket()})

    async def verify(self, challenge: dict[str, Any] | None = None) -> httpx.Response:
        challenge = challenge or (await self.challenge()).json()
        return await self.post(
            "/v1/session/verify",
            {
                "challenge_id": challenge["challenge_id"],
                "turnstile_token": f"solved:{challenge['nonce']}",
            },
        )

    async def session_key(self) -> str:
        response = await self.verify()
        assert response.status_code == 200, response.text
        return str(response.json()["session_key"])

    async def chat(self, key: str, seq: int | str, message: str = "hello") -> httpx.Response:
        return await self.post(
            "/v1/chat",
            {"message": message},
            authorization=f"Bearer {key}",
            **{"x-seq": str(seq)},
        )


@pytest.fixture
def app_settings(settings: AppSettings) -> AppSettings:
    """Settings the public app is built with. `settings` itself is session scoped
    (the test database is provisioned from it), so tests that need different app
    settings override this fixture instead."""
    return settings


@pytest.fixture
async def harness(
    app_settings: AppSettings,
    database: Database,
    redis_store: RedisStore,
    clock: FrozenClock,
    bot_factory: BotFactory,
    tmp_path: Path,
) -> AsyncIterator[Harness]:
    settings = app_settings
    static_dir = tmp_path / "static"
    (static_dir / "widget").mkdir(parents=True)
    (static_dir / "loader.js").write_text("console.log('loader')")
    (static_dir / "widget" / "widget.js").write_text("console.log('widget')")
    (static_dir / "widget" / "widget.css").write_text("body{}")
    # A lazily loaded chunk (the diagram renderer), named the way Vite names them.
    (static_dir / "widget" / "chunk-AbC_12-x.js").write_text("export const m = 1;")
    (tmp_path / "secret.txt").write_text("top secret")

    bot = await bot_factory(allowed_origins=["https://www.example.com"])
    stub = TurnstileStub(settings.chat_domain)
    responder = ScriptedResponder()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    factory = PublicAppFactory(
        settings, responder=responder, clock=clock, http=http, static_dir=static_dir
    )
    app = factory.create()
    await factory.bans.rebuild_mirror()
    await factory.exemptions.rebuild_mirror()
    identities = IdentityResolver(
        KeyDerivation.from_settings(settings).derive(PublicAppFactory.IP_HASH_LABEL)
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url=f"https://{settings.chat_domain}"
    ) as client:
        yield Harness(
            client=client,
            app=app,
            factory=factory,
            settings=settings,
            clock=clock,
            store=redis_store,
            database=database,
            bot=bot,
            responder=responder,
            turnstile=stub,
            identities=identities,
            static_dir=static_dir,
        )
    await http.aclose()
    await factory.store.close()
    await factory.database.dispose()
