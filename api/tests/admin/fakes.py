"""In-memory stand-ins for the services the admin app depends on."""

from __future__ import annotations

import base64
import ipaddress
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from scb_api.admin.errors import Conflict, NotFound
from scb_api.admin.ports import AdminRecord, SessionRecord
from scb_api.admin.schemas.bots import BotCreate, BotOut, EmbedOut, MediaOut
from scb_api.admin.schemas.common import Page, PageParams
from scb_api.admin.schemas.knowledge import SourceOut, SourceSettings, UrlSourceCreate
from scb_api.admin.schemas.providers import (
    ProviderCreate,
    ProviderOut,
    ProviderPatch,
    ProviderTestOut,
)
from scb_api.admin.security.uploads import ValidatedUpload
from scb_core.abuse import BanSignal, ScoreState
from scb_core.bots import BotConfig
from scb_core.clock import Clock
from scb_core.db.enums import AdminRole, BanKind, BanScope
from scb_core.db.models import Ban
from scb_core.pipeline.cache import CacheStats


class FakeClock(Clock):
    def __init__(self) -> None:
        self._now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


class FakeSealer:
    """Reversible but obviously not the real cipher."""

    def seal(self, plaintext: bytes, context: bytes = b"") -> bytes:
        return b"sealed:" + base64.b64encode(context) + b":" + base64.b64encode(plaintext)

    def open(self, sealed: bytes, context: bytes = b"") -> bytes:
        assert sealed.startswith(b"sealed:")
        ctx, _, body = sealed[7:].partition(b":")
        if base64.b64decode(ctx) != context:
            raise ValueError("wrong context")
        return base64.b64decode(body)


class MemoryEphemeral:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self._data: dict[str, tuple[str, datetime]] = {}

    def _live(self, key: str) -> tuple[str, datetime] | None:
        item = self._data.get(key)
        if item and item[1] <= self._clock.now():
            del self._data[key]
            return None
        return item

    async def put(self, key: str, value: str, ttl_s: int) -> None:
        self._data[key] = (value, self._clock.now() + timedelta(seconds=ttl_s))

    async def get(self, key: str) -> str | None:
        item = self._live(key)
        return item[0] if item else None

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def put_if_absent(self, key: str, value: str, ttl_s: int) -> bool:
        if self._live(key):
            return False
        await self.put(key, value, ttl_s)
        return True

    async def increment(self, key: str, ttl_s: int) -> int:
        item = self._live(key)
        if item is None:
            self._data[key] = ("1", self._clock.now() + timedelta(seconds=ttl_s))
            return 1
        n = int(item[0]) + 1
        self._data[key] = (str(n), item[1])
        return n

    async def decrement(self, key: str) -> None:
        item = self._live(key)
        if item is not None and int(item[0]) > 0:
            self._data[key] = (str(int(item[0]) - 1), item[1])

    async def ttl(self, key: str) -> int:
        item = self._live(key)
        return int((item[1] - self._clock.now()).total_seconds()) if item else 0


class MemoryRecoveryCodes:
    """In-memory RecoveryCodeStore: an admin's set of unused code hashes."""

    def __init__(self) -> None:
        self.rows: dict[UUID, set[str]] = {}

    async def replace(self, admin_id: UUID, code_hashes: Sequence[str]) -> None:
        self.rows[admin_id] = set(code_hashes)

    async def consume(self, admin_id: UUID, code_hash: str) -> bool:
        codes = self.rows.get(admin_id, set())
        if code_hash not in codes:
            return False
        codes.discard(code_hash)
        return True

    async def count(self, admin_id: UUID) -> int:
        return len(self.rows.get(admin_id, set()))

    async def clear(self, admin_id: UUID) -> None:
        self.rows.pop(admin_id, None)


class MemoryDirectory:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.rows: dict[UUID, AdminRecord] = {}

    async def find_by_email(self, email: str) -> AdminRecord | None:
        return next((a for a in self.rows.values() if a.email == email), None)

    async def get(self, admin_id: UUID) -> AdminRecord | None:
        return self.rows.get(admin_id)

    async def list(self) -> list[AdminRecord]:
        return list(self.rows.values())

    async def count(self) -> int:
        return len(self.rows)

    async def count_active(self) -> int:
        return sum(a.is_active for a in self.rows.values())

    async def create(
        self,
        email: str,
        password_hash: str,
        role: AdminRole,
        permissions: Mapping[str, str],
        totp_required: bool = False,
    ) -> AdminRecord:
        rec = AdminRecord(
            uuid4(),
            email,
            password_hash,
            None,
            True,
            self._clock.now(),
            role,
            dict(permissions),
            totp_required,
        )
        self.rows[rec.id] = rec
        return rec

    @staticmethod
    def _owners(rows: Iterable[AdminRecord]) -> int:
        return sum(a.is_active and a.role == AdminRole.OWNER for a in rows)

    def _keep_an_owner(self, admin_id: UUID, after: AdminRecord | None) -> None:
        """Refuse a change to one row (None: deleting it) that leaves no active owner."""
        others = [a for a in self.rows.values() if a.id != admin_id]
        if self._owners(self.rows.values()) and not self._owners(
            others + ([after] if after else [])
        ):
            raise Conflict("There must always be at least one active owner.")

    async def set_password_hash(self, admin_id: UUID, password_hash: str) -> None:
        self.rows[admin_id].password_hash = password_hash

    async def set_totp_secret(self, admin_id: UUID, sealed: bytes | None) -> None:
        self.rows[admin_id].totp_secret_sealed = sealed

    async def set_totp_required(self, admin_id: UUID, required: bool) -> None:
        self.rows[admin_id].totp_required = required

    async def set_active(self, admin_id: UUID, active: bool) -> None:
        row = self.rows[admin_id]
        self._keep_an_owner(admin_id, replace(row, is_active=active))
        row.is_active = active

    async def set_access(
        self, admin_id: UUID, role: AdminRole, permissions: Mapping[str, str]
    ) -> None:
        row = self.rows[admin_id]
        self._keep_an_owner(admin_id, replace(row, role=role))
        row.role, row.permissions = role, dict(permissions)

    async def delete(self, admin_id: UUID) -> None:
        self._keep_an_owner(admin_id, None)
        self.rows.pop(admin_id, None)


class MemorySessions:
    """An in-memory `SessionStore` with the same semantics as the SQL one."""

    def __init__(self) -> None:
        self.rows: dict[str, SessionRecord] = {}

    async def create(
        self,
        admin_id: UUID,
        token_hash: str,
        expires_at: datetime,
        ip: str | None,
        user_agent: str | None,
        route: str = "local",
        now: datetime | None = None,
    ) -> None:
        at = now or datetime.now(UTC)
        self.rows[token_hash] = SessionRecord(
            admin_id=admin_id,
            token_hash=token_hash,
            expires_at=expires_at,
            id=uuid4(),
            created_at=at,
            last_seen_at=at,
            ip=ip,
            user_agent=user_agent,
            route=route,
        )

    async def get(self, token_hash: str) -> SessionRecord | None:
        row = self.rows.get(token_hash)
        return replace(row) if row else None

    async def touch(self, token_hash: str, at: datetime) -> None:
        row = self.rows.get(token_hash)
        if row is not None and row.last_seen_at < at:
            row.last_seen_at = at

    async def list_for_admin(self, admin_id: UUID) -> list[SessionRecord]:
        mine = [replace(r) for r in self.rows.values() if r.admin_id == admin_id]
        return sorted(mine, key=lambda r: (-r.last_seen_at.timestamp(), str(r.id)))

    async def delete(self, token_hash: str) -> None:
        self.rows.pop(token_hash, None)

    async def delete_by_id(self, admin_id: UUID, session_id: UUID) -> bool:
        for token_hash, row in list(self.rows.items()):
            if row.id == session_id and row.admin_id == admin_id:
                del self.rows[token_hash]
                return True
        return False

    async def delete_for_admin(self, admin_id: UUID, keep_hash: str | None = None) -> int:
        gone = [h for h, r in self.rows.items() if r.admin_id == admin_id and h != keep_hash]
        for token_hash in gone:
            del self.rows[token_hash]
        return len(gone)

    async def delete_stale(self, expired_by: datetime, idle_before: datetime | None) -> int:
        def stale(r: SessionRecord) -> bool:
            idle = idle_before is not None and r.last_seen_at < idle_before
            return r.expires_at <= expired_by or idle

        gone = [h for h, r in self.rows.items() if stale(r)]
        for token_hash in gone:
            del self.rows[token_hash]
        return len(gone)


class RecordingAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def write(self, **event: Any) -> None:
        self.events.append(event)


def make_bot(name: str = "Bot", origins: list[str] | None = None) -> BotOut:
    return BotOut(
        id=uuid4(),
        public_id="b_" + uuid4().hex[:10],
        name=name,
        enabled=True,
        allowed_origins=origins or [],
        config=BotConfig(),
    )


class FakeBots:
    def __init__(self) -> None:
        self.rows: dict[UUID, BotOut] = {}
        self.media: list[tuple[UUID, str, str, bytes]] = []
        self.last_update: dict[str, Any] = {}
        self.cleared: list[UUID] = []
        self.cache = CacheStats(
            enabled=True,
            entries=3,
            hits=7,
            misses=3,
            hit_rate=0.7,
            last_cleared_at=None,
            ttl_hours=168,
            max_entries=500,
        )

    async def list_bots(self, page: PageParams) -> Page[BotOut]:
        return Page[BotOut](items=list(self.rows.values())[: page.limit])

    async def get(self, bot_id: UUID) -> BotOut:
        if bot_id not in self.rows:
            raise NotFound()
        return self.rows[bot_id]

    async def create(self, body: BotCreate) -> BotOut:
        bot = make_bot(body.name, body.allowed_origins)
        bot.config = body.config
        self.rows[bot.id] = bot
        return bot

    async def update(self, bot_id: UUID, **changes: Any) -> BotOut:
        bot = await self.get(bot_id)
        self.last_update = changes
        if changes.get("name"):
            bot.name = changes["name"]
        if changes.get("enabled") is not None:
            bot.enabled = changes["enabled"]
        return bot

    async def embed(self, bot_id: UUID) -> EmbedOut:
        bot = await self.get(bot_id)
        return EmbedOut(
            public_id=bot.public_id,
            loader_snippet="<script>",
            iframe_snippet="<iframe>",
            embed_url="https://chat.test/embed/" + bot.public_id,
        )

    async def save_media(self, bot_id: UUID, kind: str, mime: str, data: bytes) -> MediaOut:
        await self.get(bot_id)
        self.media.append((bot_id, kind, mime, data))
        media_id = uuid4()
        return MediaOut(media_id=media_id, url=f"/api/v1/media/{media_id}")

    async def read_media(self, media_id: UUID) -> tuple[bytes, str]:
        raise NotFound()

    async def cache_stats(self, bot_id: UUID) -> CacheStats:
        await self.get(bot_id)
        return self.cache

    async def clear_cache(self, bot_id: UUID) -> CacheStats:
        await self.get(bot_id)
        self.cleared.append(bot_id)
        self.cache = self.cache.model_copy(update={"entries": 0, "hits": 0, "misses": 0})
        return self.cache


class FakeProviders:
    """Keeps credentials the way the real service must: only inside, never out."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.rows: dict[UUID, ProviderOut] = {}
        self.stored_credentials: dict[UUID, dict[str, str]] = {}

    def _out(self, pid: UUID, base: ProviderOut | None, **kw: Any) -> ProviderOut:
        creds = self.stored_credentials[pid]
        now = self._clock.now()
        data = {
            "id": pid,
            "created_at": base.created_at if base else now,
            "updated_at": now,
            "credentials_set": bool(creds),
            "credential_fields_set": sorted(creds),
            **kw,
        }
        return ProviderOut(**data)

    async def list(self) -> Page[ProviderOut]:
        return Page[ProviderOut](items=list(self.rows.values()))

    async def create(self, body: ProviderCreate) -> ProviderOut:
        pid = uuid4()
        self.stored_credentials[pid] = dict(body.credentials)
        out = self._out(
            pid, None, name=body.name, kind=body.kind, base_url=body.base_url, enabled=body.enabled
        )
        self.rows[pid] = out
        return out

    async def update(self, provider_id: UUID, body: ProviderPatch) -> ProviderOut:
        if provider_id not in self.rows:
            raise NotFound()
        cur = self.rows[provider_id]
        if body.credentials is not None:
            self.stored_credentials[provider_id] = dict(body.credentials)
        out = self._out(
            provider_id,
            cur,
            name=body.name or cur.name,
            kind=cur.kind,
            base_url=body.base_url or cur.base_url,
            enabled=cur.enabled if body.enabled is None else body.enabled,
        )
        self.rows[provider_id] = out
        return out

    async def delete(self, provider_id: UUID) -> None:
        if provider_id not in self.rows:
            raise NotFound()
        raise Conflict("In use.")

    async def test(self, provider_id: UUID) -> ProviderTestOut:
        return ProviderTestOut(ok=True, latency_ms=1, detail=None)


class FakeKnowledge:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.files: list[tuple[UUID, str, str, bytes]] = []
        self.staged: list[ValidatedUpload] = []

    def _source(self, bot_id: UUID, kind: str, origin: str, filename: str | None) -> SourceOut:
        from scb_api.admin.schemas.knowledge import SourceCounts

        return SourceOut(
            id=uuid4(),
            bot_id=bot_id,
            kind=kind,
            origin=origin,
            filename=filename,
            settings=SourceSettings(),
            status="queued",
            error=None,
            last_ingested_at=None,
            counts=SourceCounts(),
            created_at=self._clock.now(),
        )

    async def add_files(self, bot_id: UUID, files: list[ValidatedUpload]) -> list[SourceOut]:
        out = []
        for upload in files:
            # Read now: the staged file is removed once the request ends.
            self.files.append((bot_id, upload.filename, upload.mime, await upload.read()))
            self.staged.append(upload)
            out.append(self._source(bot_id, "file", f"file:{upload.filename}", upload.filename))
        return out

    async def add_url(self, bot_id: UUID, body: UrlSourceCreate) -> SourceOut:
        return self._source(bot_id, "crawl" if body.crawl else "url", body.url, None)


# --- Graded bans: stand-ins for the gateway's guard, ban service and database ---


@dataclass(frozen=True)
class FakeExplanation:
    """Shape of `scb_core.abuse.ScoreExplanation`."""

    score: float = 0.0
    state: ScoreState = ScoreState.CLEAR
    hard_points: float = 0.0
    medium_events: int = 0
    good_replies: int = 0
    trusted: bool = False
    signals: Sequence[BanSignal] = ()


class FakeGuard:
    """Records forgive() calls and hands out a preset explanation."""

    def __init__(self, explanation: FakeExplanation | None = None) -> None:
        self.explanation = explanation or FakeExplanation()
        self.explained: list[str] = []
        self.forgiven: list[str] = []

    async def explain(self, ip_hash: str) -> FakeExplanation:
        self.explained.append(ip_hash)
        return self.explanation

    async def forgive(self, ip_hash: str) -> None:
        self.forgiven.append(ip_hash)


class FakeBanService:
    """The parts of `BanService` the admin ban actions call."""

    def __init__(self, ip_hash: str | None = "hash-of-visitor") -> None:
        self.ip_hash = ip_hash
        self.lifted: list[tuple[UUID, bool, str | None]] = []

    async def lift(
        self, ban_id: UUID, *, mistake: bool = False, note: str | None = None
    ) -> str | None:
        self.lifted.append((ban_id, mistake, note))
        return self.ip_hash


class FakeScores:
    def __init__(self) -> None:
        self.cleared: list[str] = []

    async def clear(self, ip_hash: str) -> None:
        self.cleared.append(ip_hash)


class FakeResult:
    def __init__(self, rows: Sequence[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return self._rows


class FakeSession:
    def __init__(self, db: FakeDatabase) -> None:
        self._db = db

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, model: type, key: Any, **kw: Any) -> Any:
        return self._db.rows.get(key)

    async def execute(self, query: Any) -> FakeResult:
        return FakeResult(self._db.results)

    async def scalars(self, query: Any) -> list[Any]:
        return list(self._db.rows.values())


class FakeDatabase:
    """`session()` gives rows by primary key, and `results` for any execute()."""

    def __init__(self, rows: Mapping[Any, Any] | None = None) -> None:
        self.rows: dict[Any, Any] = dict(rows or {})
        self.results: list[Any] = []

    def session(self) -> FakeSession:
        return FakeSession(self)


def ban_row(**over: Any) -> Ban:
    """An unsaved `Ban` row; graded-ban columns are set as attributes."""
    extra = {k: over.pop(k) for k in ("signals", "false_positive", "lift_note") if k in over}
    base: dict[str, Any] = dict(
        id=UUID("1a2b3c4d-0000-4000-8000-000000000000"),
        network=ipaddress.ip_network("203.0.113.7/32"),
        ip_hash="hash-of-visitor",
        scope=BanScope.BOT,
        bot_id=uuid4(),
        kind=BanKind.TEMPORARY,
        reason="tampering",
        starts_at=datetime(2026, 12, 9, 11, 0, tzinfo=UTC),
        ends_at=datetime(2026, 12, 9, 13, 0, tzinfo=UTC),
        created_by=None,
        flagged_for_permanent=False,
        evidence_request_ids=[7],
        lifted_at=None,
    )
    row = Ban(**{**base, **over})
    for key, value in extra.items():
        setattr(row, key, value)
    return row
