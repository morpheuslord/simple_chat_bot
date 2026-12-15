"""Interfaces the admin app needs from the rest of the platform.

The real implementations sit on the database, Redis and the core services.
Handlers only see these Protocols, so tests inject fakes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from scb_core.abuse import BanSignal, ScoreState
from scb_core.db.enums import AdminRole
from scb_core.pipeline.cache import CacheStats

from .schemas.bots import BotCreate, BotOut, EmbedOut, MediaOut
from .schemas.common import Page, PageParams
from .schemas.ip_intel import IpReputation
from .schemas.knowledge import (
    ChunkOut,
    ImageOut,
    PreviewOut,
    ReviewDecision,
    ReviewItem,
    ReviewResult,
    SourceOut,
    UrlSourceCreate,
)
from .schemas.lab import (
    ActualQuery,
    ActualSpendOut,
    CalculatorOut,
    CalculatorRequest,
    CompareOut,
    PlaygroundCompare,
    PlaygroundRun,
    RunResult,
    TestCaseIn,
    TestCaseOut,
    TestCasePatch,
    TestRunCreate,
    TestRunDetail,
    TestRunOut,
    TestSetOut,
    TokenAveragesOut,
)
from .schemas.providers import (
    CatalogModelOut,
    ImportDefaultsOut,
    ModelInUseOut,
    OverviewOut,
    PriceCatalogOut,
    PriceOut,
    PriceUpsert,
    ProviderCreate,
    ProviderOut,
    ProviderPatch,
    ProviderTestOut,
    RotateOut,
    SettingsOut,
    SettingsPatch,
)
from .schemas.security import (
    BanCreate,
    BanLift,
    BanOut,
    ExemptionCreate,
    ExemptionOut,
    RequestFilter,
    RequestRow,
    ScoreHistoryOut,
)
from .security.uploads import ValidatedUpload


class Clock(Protocol):
    def now(self) -> datetime: ...


class Sealer(Protocol):
    """Seals small secrets for storage (SecretBox); `context` ties a value to its row."""

    def seal(self, plaintext: bytes, context: bytes = b"") -> bytes: ...
    def open(self, sealed: bytes, context: bytes = b"") -> bytes: ...


@dataclass
class AdminRecord:
    """An admin row as the auth code sees it (never sent to the client)."""

    id: UUID
    email: str
    password_hash: str
    totp_secret_sealed: bytes | None
    is_active: bool
    created_at: datetime
    role: AdminRole
    permissions: dict[str, Any]  # stored {area: level}; read through AccessPolicy
    totp_required: bool = False  # this user's own flag; see TotpPolicy for the full rule


@dataclass
class SessionRecord:
    """A signed-in session. Only the hash of its token is ever stored."""

    admin_id: UUID
    token_hash: str
    expires_at: datetime
    id: UUID
    created_at: datetime
    last_seen_at: datetime
    ip: str | None = None
    user_agent: str | None = None
    route: str = "local"  # "local" (LAN listener) or "console" (the console tunnel)


class AdminDirectory(Protocol):
    """Admin accounts. `set_active`, `set_access` and `delete` raise Conflict
    instead of leaving the install without an active owner."""

    async def find_by_email(self, email: str) -> AdminRecord | None: ...
    async def get(self, admin_id: UUID) -> AdminRecord | None: ...
    async def list(self) -> list[AdminRecord]: ...
    async def count(self) -> int: ...
    async def count_active(self) -> int: ...
    async def create(
        self,
        email: str,
        password_hash: str,
        role: AdminRole,
        permissions: Mapping[str, str],
        totp_required: bool = False,
    ) -> AdminRecord: ...
    async def set_password_hash(self, admin_id: UUID, password_hash: str) -> None: ...
    async def set_totp_secret(self, admin_id: UUID, sealed: bytes | None) -> None: ...
    async def set_totp_required(self, admin_id: UUID, required: bool) -> None: ...
    async def set_active(self, admin_id: UUID, active: bool) -> None: ...
    async def set_access(
        self, admin_id: UUID, role: AdminRole, permissions: Mapping[str, str]
    ) -> None: ...
    async def delete(self, admin_id: UUID) -> None: ...


class SessionStore(Protocol):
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
        """Store a new session. `now` (the app clock) fills created_at and last_seen_at."""
        ...

    async def get(self, token_hash: str) -> SessionRecord | None: ...
    async def touch(self, token_hash: str, at: datetime) -> None:
        """Record that the session was used at `at`."""
        ...

    async def list_for_admin(self, admin_id: UUID) -> list[SessionRecord]:
        """The admin's sessions, newest activity first."""
        ...

    async def delete(self, token_hash: str) -> None: ...
    async def delete_by_id(self, admin_id: UUID, session_id: UUID) -> bool:
        """Delete one of this admin's sessions. False when they have none with that id."""
        ...

    async def delete_for_admin(self, admin_id: UUID, keep_hash: str | None = None) -> int:
        """Delete the admin's sessions (all but `keep_hash`); returns how many went."""
        ...

    async def delete_stale(self, expired_by: datetime, idle_before: datetime | None) -> int:
        """Delete every session that expired by `expired_by` or was last used before
        `idle_before` (None: no idle limit); returns how many went."""
        ...


class RecoveryCodeStore(Protocol):
    """Keyed hashes of an admin's unused two-factor recovery codes."""

    async def replace(self, admin_id: UUID, code_hashes: Sequence[str]) -> None:
        """Swap the admin's whole set for these hashes."""
        ...

    async def consume(self, admin_id: UUID, code_hash: str) -> bool:
        """Remove one matching code; True only for the one caller that removed it."""
        ...

    async def count(self, admin_id: UUID) -> int: ...
    async def clear(self, admin_id: UUID) -> None: ...


@dataclass
class RemoteAccessRecord:
    """The stored remote access settings (the `remote_access` row in `settings`).

    `enabled` is True or False once an owner has saved a choice in the
    dashboard, and None while nobody has (no row yet, or a row without a
    yes/no in it).
    """

    enabled: bool | None = None
    console_domain: str | None = None
    tunnel_token_sealed: bytes | None = None
    access_team_domain: str | None = None
    access_aud: str | None = None

    def turned_on(self, environment_configured: bool) -> bool:
        """Whether remote access is on.

        A choice saved in the dashboard always wins, so turning it off sticks
        across restarts. Until someone makes that choice, it is on exactly when
        the environment sets up the console (`environment_configured`: both
        CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set).
        """
        return environment_configured if self.enabled is None else self.enabled


class SettingRowStore[RecordT](Protocol):
    """One settings record the dashboard can change (a row in `settings` in production)."""

    async def load(self) -> RecordT: ...
    async def save(self, record: RecordT) -> None: ...


class RemoteAccessStore(SettingRowStore[RemoteAccessRecord], Protocol):
    """The remote access settings."""


@dataclass
class IpIntelRecord:
    """The stored AbuseIPDB settings (the `ip_intel` row in `settings`).

    The key is sealed with the install's SecretBox. ABUSEIPDB_API_KEY in the
    environment, when set, is used instead of it.
    """

    api_key_sealed: bytes | None = None
    max_age_days: int = 90


class IpIntelStore(SettingRowStore[IpIntelRecord], Protocol):
    """The AbuseIPDB settings."""


class IpReputationSource(Protocol):
    """Somewhere to ask who is behind a public IP address (AbuseIPDB in production).

    Failures are raised as the admin errors the dashboard knows:
    `IpIntelKeyRejected`, `IpIntelRateLimited` and `IpIntelUnavailable`.
    """

    async def check(self, ip: str, max_age_days: int, api_key: str) -> IpReputation:
        """What is known about `ip` (already normalised and public); `cached` is False."""
        ...


@dataclass
class ConnectorStatus:
    """What the console-tunnel supervisor last reported."""

    state: str  # stopped | starting | connected | error
    connections: int
    detail: str | None
    updated_at: datetime | None


class ConnectorStatusSource(Protocol):
    async def read(self) -> ConnectorStatus | None:
        """The latest report, or None when no supervisor has reported lately."""
        ...


@dataclass
class DomainProbeResult:
    """One HTTPS request to the console domain: the status, a short body, or the failure."""

    status: int | None
    body: str = ""
    location: str | None = None
    cf_ray: bool = False  # the answer came through Cloudflare
    error: str | None = None


class DomainProbe(Protocol):
    async def probe(self, domain: str) -> DomainProbeResult: ...


class EphemeralStore(Protocol):
    """Short-lived keys with expiry (Redis in production)."""

    async def put(self, key: str, value: str, ttl_s: int) -> None: ...
    async def get(self, key: str) -> str | None: ...
    async def delete(self, key: str) -> None: ...
    async def put_if_absent(self, key: str, value: str, ttl_s: int) -> bool: ...
    async def increment(self, key: str, ttl_s: int) -> int:
        """Add one; the expiry is set when the key is created."""
        ...

    async def decrement(self, key: str) -> None:
        """Take one back; never below zero, and a missing key stays missing."""
        ...

    async def ttl(self, key: str) -> int:
        """Seconds left, 0 when missing."""
        ...


class AuditSink(Protocol):
    """Writes one admin audit event (a `requests` row with kind=security)."""

    async def write(
        self,
        *,
        event: str,
        admin_id: UUID | None,
        ip: str | None,
        bot_id: UUID | None,
        details: dict[str, Any],
    ) -> None: ...


class MediaUpload(Protocol):
    filename: str
    content_type: str
    data: bytes


class BotService(Protocol):
    async def list_bots(self, page: PageParams) -> Page[BotOut]: ...
    async def get(self, bot_id: UUID) -> BotOut: ...
    async def create(self, body: BotCreate) -> BotOut: ...
    async def update(
        self,
        bot_id: UUID,
        *,
        name: str | None,
        enabled: bool | None,
        allowed_origins: list[str] | None,
        config: dict[str, Any] | None,
    ) -> BotOut: ...
    async def embed(self, bot_id: UUID) -> EmbedOut: ...
    async def save_media(self, bot_id: UUID, kind: str, mime: str, data: bytes) -> MediaOut: ...
    async def read_media(self, media_id: UUID) -> tuple[bytes, str]: ...
    async def cache_stats(self, bot_id: UUID) -> CacheStats: ...
    async def clear_cache(self, bot_id: UUID) -> CacheStats: ...


class KnowledgeService(Protocol):
    async def list_sources(self, bot_id: UUID, page: PageParams) -> Page[SourceOut]: ...
    async def add_files(self, bot_id: UUID, files: list[ValidatedUpload]) -> list[SourceOut]:
        """Checked uploads, still staged on the media disk. The service moves each
        one into place; whatever it leaves behind is removed afterwards."""
        ...

    async def add_url(self, bot_id: UUID, body: UrlSourceCreate) -> SourceOut: ...
    async def get_source(self, source_id: UUID) -> SourceOut: ...
    async def reingest(self, source_id: UUID) -> SourceOut: ...
    async def delete_source(self, source_id: UUID) -> None: ...
    async def list_chunks(
        self,
        bot_id: UUID,
        state: str | None,
        source_id: UUID | None,
        q: str | None,
        page: PageParams,
    ) -> Page[ChunkOut]: ...
    async def list_images(
        self, bot_id: UUID, state: str | None, source_id: UUID | None, page: PageParams
    ) -> Page[ImageOut]: ...
    async def image_file(self, image_id: UUID) -> tuple[bytes, str]: ...
    async def review_queue(
        self, bot_id: UUID, item_type: str | None, page: PageParams
    ) -> Page[ReviewItem]: ...
    async def decide(self, bot_id: UUID, body: ReviewDecision) -> ReviewResult: ...
    async def set_chunk_state(self, chunk_id: UUID, state: str) -> ChunkOut: ...
    async def set_image_state(self, image_id: UUID, state: str) -> ImageOut: ...
    async def preview(self, bot_id: UUID, question: str, top_k: int) -> PreviewOut: ...


class IngestionQueue(Protocol):
    """Hands a source to the worker (`scb_core.knowledge.jobs.IngestionQueue`).

    Sets the source to `queued`, ignores repeats, and raises LookupError
    for an unknown source.
    """

    async def enqueue_source(self, source_id: UUID) -> None: ...


class ScoreExplanationView(Protocol):
    """What `AbuseGuard.explain` returns (`scb_core.abuse.ScoreExplanation`)."""

    @property
    def score(self) -> float: ...
    @property
    def state(self) -> ScoreState: ...
    @property
    def hard_points(self) -> float: ...
    @property
    def medium_events(self) -> int: ...
    @property
    def good_replies(self) -> int: ...
    @property
    def trusted(self) -> bool: ...
    @property
    def signals(self) -> Sequence[BanSignal]: ...


class AbuseInspector(Protocol):
    """The parts of the gateway's `AbuseGuard` the admin app uses."""

    async def explain(self, ip_hash: str) -> ScoreExplanationView:
        """Score, state and the recent signals behind them."""
        ...

    async def forgive(self, ip_hash: str) -> None:
        """Clear score, signals and the re-verify stamp (after a mistaken ban)."""
        ...


class BanActions(Protocol):
    """Changes to bans and exemptions; they must also update the gateway's Redis copies."""

    async def impose_manual(self, body: BanCreate, admin_id: UUID) -> UUID: ...
    async def lift(self, ban_id: UUID, *, mistake: bool = False, note: str | None = None) -> None:
        """End a ban. `mistake` marks it a false positive and forgives the network's score."""
        ...

    async def confirm_permanent(self, ban_id: UUID, admin_id: UUID) -> None: ...
    async def dismiss_flag(self, ban_id: UUID) -> None: ...
    async def add_exemption(self, body: ExemptionCreate, admin_id: UUID) -> UUID: ...
    async def remove_exemption(self, exemption_id: UUID) -> None: ...


class RunExecutor(Protocol):
    """Executes a queued test run through the pipeline in test mode."""

    async def start(self, run_id: UUID) -> None: ...
    async def cancel(self, run_id: UUID) -> None: ...


class RequestLogService(Protocol):
    async def list(self, flt: RequestFilter, page: PageParams) -> Page[RequestRow]: ...
    async def get(self, request_id: int) -> RequestRow: ...
    async def score_history(self, ip_hash: str) -> ScoreHistoryOut: ...


class BanAdminService(Protocol):
    async def list_bans(
        self, status: str, scope: str | None, bot_id: UUID | None, page: PageParams
    ) -> Page[BanOut]: ...
    async def create_manual(self, body: BanCreate, admin_id: UUID) -> BanOut: ...
    async def lift(self, ban_id: UUID, body: BanLift | None = None) -> BanOut: ...
    async def permanent_review(self, page: PageParams) -> Page[BanOut]: ...
    async def confirm_permanent(self, ban_id: UUID, admin_id: UUID) -> BanOut: ...
    async def dismiss_flag(self, ban_id: UUID) -> BanOut: ...
    async def list_exemptions(self, page: PageParams) -> Page[ExemptionOut]: ...
    async def add_exemption(self, body: ExemptionCreate, admin_id: UUID) -> ExemptionOut: ...
    async def remove_exemption(self, exemption_id: UUID) -> None: ...


class ProviderService(Protocol):
    async def list(self) -> Page[ProviderOut]: ...
    async def create(self, body: ProviderCreate) -> ProviderOut: ...
    async def update(self, provider_id: UUID, body: ProviderPatch) -> ProviderOut: ...
    async def delete(self, provider_id: UUID) -> None: ...
    async def test(self, provider_id: UUID) -> ProviderTestOut: ...


class ProviderProbe(Protocol):
    """Makes one tiny live call to a provider (needs the model layer)."""

    async def probe(self, provider_id: UUID) -> ProviderTestOut: ...


class PriceService(Protocol):
    async def list(
        self, provider_kind: str | None, q: str | None, page: PageParams
    ) -> Page[PriceOut]: ...
    async def upsert(self, body: PriceUpsert) -> PriceOut: ...
    async def delete(self, price_id: UUID) -> None: ...
    async def import_defaults(self) -> ImportDefaultsOut: ...
    async def revert(self, price_id: UUID) -> PriceOut: ...
    async def catalog_status(self) -> PriceCatalogOut: ...
    async def refresh_catalog(self) -> PriceCatalogOut: ...
    async def catalog_models(
        self, provider_kind: str | None, q: str | None
    ) -> Sequence[CatalogModelOut]: ...
    async def in_use(self) -> Sequence[ModelInUseOut]: ...


class SettingsService(Protocol):
    async def get(self) -> SettingsOut: ...
    async def patch(self, body: SettingsPatch) -> SettingsOut: ...
    async def rotate_signing_keys(self) -> RotateOut: ...
    async def totp_required_for_all(self) -> bool:
        """The install-wide "require two-factor for every user" switch (read at every login)."""
        ...


class OverviewService(Protocol):
    async def overview(self, range_: str, bot_id: UUID | None) -> OverviewOut: ...


class PlaygroundService(Protocol):
    async def run(self, body: PlaygroundRun) -> RunResult: ...
    async def compare(self, body: PlaygroundCompare) -> CompareOut: ...


class LabService(Protocol):
    async def list_sets(self, bot_id: UUID, page: PageParams) -> Page[TestSetOut]: ...
    async def create_set(self, bot_id: UUID, name: str) -> TestSetOut: ...
    async def rename_set(self, set_id: UUID, name: str) -> TestSetOut: ...
    async def delete_set(self, set_id: UUID) -> None: ...
    async def list_cases(self, set_id: UUID, page: PageParams) -> Page[TestCaseOut]: ...
    async def create_case(self, set_id: UUID, body: TestCaseIn) -> TestCaseOut: ...
    async def update_case(self, case_id: UUID, body: TestCasePatch) -> TestCaseOut: ...
    async def delete_case(self, case_id: UUID) -> None: ...
    async def start_run(self, set_id: UUID, body: TestRunCreate, admin_id: UUID) -> TestRunOut: ...
    async def list_runs(
        self, test_set_id: UUID | None, bot_id: UUID | None, page: PageParams
    ) -> Page[TestRunOut]: ...
    async def get_run(self, run_id: UUID, include_results: bool = True) -> TestRunDetail: ...
    async def cancel_run(self, run_id: UUID) -> TestRunOut: ...


class CostService(Protocol):
    async def actual(self, query: ActualQuery) -> ActualSpendOut: ...
    async def token_averages(self, bot_id: UUID | None) -> TokenAveragesOut: ...
    async def calculate(self, body: CalculatorRequest) -> CalculatorOut: ...
