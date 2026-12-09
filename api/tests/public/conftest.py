"""A fully wired public app on real Redis, with fakes only for W1/W6 pieces."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

_FAKES = Path(__file__).parents[3] / "core" / "tests" / "abuse" / "w1_fakes.py"
_spec = importlib.util.spec_from_file_location("w1_fakes", _FAKES)
assert _spec and _spec.loader
if "w1_fakes" not in sys.modules:
    sys.modules["w1_fakes"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["w1_fakes"])
sys.modules["w1_fakes"].install()

from scb_api.public.app import PublicApp  # noqa: E402
from scb_api.public.assets import StaticAssetController  # noqa: E402
from scb_api.public.chat import ChatController  # noqa: E402
from scb_api.public.embed import EmbedController  # noqa: E402
from scb_api.public.gateway import PublicGateway  # noqa: E402
from scb_api.public.health import HealthController  # noqa: E402
from scb_api.public.pages import PageRenderer  # noqa: E402
from scb_api.public.responder import ChatReply, ChatTurn, PlaceholderResponder  # noqa: E402
from scb_api.public.session import SessionController  # noqa: E402
from scb_api.security.challenges import ChallengeService  # noqa: E402
from scb_api.security.headers import ContentSecurityPolicy  # noqa: E402
from scb_api.security.sessions import SessionService  # noqa: E402
from scb_api.security.turnstile import TurnstileVerifier  # noqa: E402
from scb_core.abuse.bans import ActiveBan, BanKind, BanScope  # noqa: E402
from scb_core.abuse.events import ScoringEvent  # noqa: E402
from scb_core.abuse.guard import AbuseGuard  # noqa: E402
from scb_core.abuse.identity import ClientIdentity, IdentityResolver  # noqa: E402
from scb_core.abuse.policy import GatewayPolicy, StaticPolicySource  # noqa: E402
from scb_core.abuse.rate_limit import RateLimiter  # noqa: E402
from scb_core.abuse.scores import ScoreKeeper  # noqa: E402
from scb_core.bots import BotRepository, BotView  # noqa: E402
from scb_core.clock import FrozenClock  # noqa: E402
from scb_core.crypto import SignedTokenCodec  # noqa: E402
from scb_core.redis_store import RedisStore  # noqa: E402

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:56379/5")
CHAT_DOMAIN = "chat.example.com"
CHAT_ORIGIN = f"https://{CHAT_DOMAIN}"
HOST_PAGE = "https://www.example.com/pricing?x=1"
VISITOR_IP = "203.0.113.50"
UA = "Mozilla/5.0 (test)"


class FakeBans:
    def __init__(self, clock: FrozenClock) -> None:
        self.clock = clock
        self.active: dict[str, ActiveBan] = {}

    async def check(self, identity: ClientIdentity, bot: BotView | None) -> ActiveBan | None:
        ban = self.active.get(identity.network)
        if ban and ban.ends_at and ban.ends_at <= self.clock.now():
            return None
        return ban

    async def impose_temporary(self, identity: ClientIdentity, reason: str) -> ActiveBan:
        ban = ActiveBan(
            id=uuid.uuid4(),
            network=identity.network,
            kind=BanKind.TEMPORARY,
            scope=BanScope.INSTALL,
            ends_at=self.clock.now() + timedelta(hours=1),
        )
        self.active[identity.network] = ban
        return ban


class FakeExemptions:
    def __init__(self) -> None:
        self.ips: set[str] = set()

    async def contains(self, ip: str) -> bool:
        return ip in self.ips


@dataclass
class FakeRequestLog:
    security_rows: list[dict[str, Any]] = field(default_factory=list)
    chat_rows: list[dict[str, Any]] = field(default_factory=list)

    async def security(self, **row: Any) -> None:
        self.security_rows.append(row)

    async def chat(self, **row: Any) -> None:
        self.chat_rows.append(row)

    def reasons(self) -> list[str]:
        return [r["details"]["reason"] for r in self.security_rows]


class ScriptedResponder:
    """Replies with whatever the test queued, else the placeholder."""

    def __init__(self) -> None:
        self.queue: list[ChatReply | Exception] = []
        self.turns: list[ChatTurn] = []

    async def respond(self, turn: ChatTurn) -> ChatReply:
        self.turns.append(turn)
        if self.queue:
            item = self.queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return await PlaceholderResponder().respond(turn)


class TurnstileStub:
    """Mock transport for siteverify; echoes the cdata it is told to expect."""

    def __init__(self) -> None:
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
            "hostname": CHAT_DOMAIN,
            "action": "chat",
            "cdata": token.removeprefix("solved:"),
            "error-codes": [],
        } | self.override
        return httpx.Response(200, content=json.dumps(body).encode())


@dataclass
class Harness:
    client: httpx.AsyncClient
    clock: FrozenClock
    store: RedisStore
    bots: BotRepository
    bot: BotView
    log: FakeRequestLog
    bans: FakeBans
    exemptions: FakeExemptions
    responder: ScriptedResponder
    turnstile: TurnstileStub
    codec: SignedTokenCodec
    guard: AbuseGuard
    identities: IdentityResolver
    static_dir: Path
    ip: str = VISITOR_IP
    ua: str = UA

    def headers(self, **extra: str) -> dict[str, str]:
        base = {"cf-connecting-ip": self.ip, "user-agent": self.ua}
        return base | extra

    def api_headers(self, **extra: str) -> dict[str, str]:
        return self.headers(origin=CHAT_ORIGIN, **{"sec-fetch-site": "same-origin"}, **extra)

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

    async def score(self) -> float:
        identity = self.identities.resolve([self.ip], self.ua)
        return (await self.guard.standing(identity, None)).score


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()


@pytest.fixture
def policy() -> GatewayPolicy:
    return GatewayPolicy()


@pytest_asyncio.fixture(loop_scope="function")
async def harness(
    clock: FrozenClock, policy: GatewayPolicy, tmp_path: Path
) -> AsyncIterator[Harness]:
    store = RedisStore(TEST_REDIS_URL)
    await store.client.flushdb()
    static_dir = tmp_path / "static"
    (static_dir / "widget").mkdir(parents=True)
    (static_dir / "loader.js").write_text("console.log('loader')")
    (static_dir / "widget" / "widget.js").write_text("console.log('widget')")
    (static_dir / "widget" / "widget.css").write_text("body{}")
    (tmp_path / "secret.txt").write_text("top secret")

    bot = BotView(public_id="b_test", allowed_origins=["https://www.example.com"])
    bots = BotRepository([bot])
    codec = SignedTokenCodec(clock=clock)
    identities = IdentityResolver(b"h" * 32)
    log = FakeRequestLog()
    bans = FakeBans(clock)
    exemptions = FakeExemptions()
    policies = StaticPolicySource(policy)
    guard = AbuseGuard(ScoreKeeper(store, clock), bans, exemptions, policies, store, clock)  # type: ignore[arg-type]
    gateway = PublicGateway(
        identities,
        guard,
        RateLimiter(store, clock),
        log,
        policies,
        clock,
        CHAT_ORIGIN,  # type: ignore[arg-type]
    )
    stub = TurnstileStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    turnstile = TurnstileVerifier(http, SecretStr("secret"), CHAT_DOMAIN)
    responder = ScriptedResponder()
    sessions = SessionService(store, clock)
    assets = StaticAssetController(static_dir)
    pages = PageRenderer(ContentSecurityPolicy(), assets.version())
    app = PublicApp(
        gateway,
        EmbedController(gateway, bots, codec, pages, "site-key"),
        SessionController(
            gateway, bots, codec, ChallengeService(store, clock), sessions, turnstile
        ),
        ChatController(gateway, bots, codec, sessions, responder),
        assets,
        HealthController([store.client.ping]),
        policy.max_body_bytes,
    ).build()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=CHAT_ORIGIN) as client:
        yield Harness(
            client=client,
            clock=clock,
            store=store,
            bots=bots,
            bot=bot,
            log=log,
            bans=bans,
            exemptions=exemptions,
            responder=responder,
            turnstile=stub,
            codec=codec,
            guard=guard,
            identities=identities,
            static_dir=static_dir,
        )
    await http.aclose()
    await store.client.flushdb()
    await store.client.aclose()


__all__ = ["Harness", "ScoringEvent"]
