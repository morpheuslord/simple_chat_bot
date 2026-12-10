"""Interfaces the admin app needs from the rest of the platform.

The real implementations sit on the database, Redis and the core services.
Handlers only see these Protocols, so tests inject fakes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from scb_core.db.enums import AdminRole

from .schemas.bots import BotCreate, BotOut, EmbedOut, MediaOut
from .schemas.common import Page, PageParams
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
    ImportDefaultsOut,
    OverviewOut,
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
    BanOut,
    ExemptionCreate,
    ExemptionOut,
    RequestFilter,
    RequestRow,
    ScoreHistoryOut,
)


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


@dataclass
class SessionRecord:
    admin_id: UUID
    token_hash: str
    expires_at: datetime


class AdminDirectory(Protocol):
    """Admin accounts. `set_active`, `set_access` and `delete` raise Conflict
    instead of leaving the install without an active owner."""

    async def find_by_email(self, email: str) -> AdminRecord | None: ...
    async def get(self, admin_id: UUID) -> AdminRecord | None: ...
    async def list(self) -> list[AdminRecord]: ...
    async def count(self) -> int: ...
    async def count_active(self) -> int: ...
    async def create(
        self, email: str, password_hash: str, role: AdminRole, permissions: Mapping[str, str]
    ) -> AdminRecord: ...
    async def set_password_hash(self, admin_id: UUID, password_hash: str) -> None: ...
    async def set_totp_secret(self, admin_id: UUID, sealed: bytes | None) -> None: ...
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
    ) -> None: ...
    async def get(self, token_hash: str) -> SessionRecord | None: ...
    async def delete(self, token_hash: str) -> None: ...
    async def delete_for_admin(self, admin_id: UUID, keep_hash: str | None = None) -> None: ...


class EphemeralStore(Protocol):
    """Short-lived keys with expiry (Redis in production)."""

    async def put(self, key: str, value: str, ttl_s: int) -> None: ...
    async def get(self, key: str) -> str | None: ...
    async def delete(self, key: str) -> None: ...
    async def put_if_absent(self, key: str, value: str, ttl_s: int) -> bool: ...
    async def increment(self, key: str, ttl_s: int) -> int:
        """Add one; the expiry is set when the key is created."""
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


class KnowledgeService(Protocol):
    async def list_sources(self, bot_id: UUID, page: PageParams) -> Page[SourceOut]: ...
    async def add_files(self, bot_id: UUID, files: list[tuple[str, str, bytes]]) -> list[SourceOut]:
        """Files as (original name, detected mime, bytes)."""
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


class BanActions(Protocol):
    """Changes to bans and exemptions; they must also update the gateway's Redis copies."""

    async def impose_manual(self, body: BanCreate, admin_id: UUID) -> UUID: ...
    async def lift(self, ban_id: UUID) -> None: ...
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
    async def lift(self, ban_id: UUID) -> BanOut: ...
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


class SettingsService(Protocol):
    async def get(self) -> SettingsOut: ...
    async def patch(self, body: SettingsPatch) -> SettingsOut: ...
    async def rotate_signing_keys(self) -> RotateOut: ...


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
