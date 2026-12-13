"""Read-only views over the request log: requests, overview, bans, cost analysis."""

from __future__ import annotations

import builtins
import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, ClassVar, cast
from uuid import UUID

from pydantic import ValidationError
from scb_core.bots import ModelRef
from scb_core.db import Database
from scb_core.db.enums import (
    BanKind,
    BanScope,
    ItemState,
    ProviderKind,
    RequestKind,
    SourceStatus,
    UsageStage,
)
from scb_core.db.models import (
    Ban,
    Bot,
    IpExemption,
    KnowledgeChunk,
    KnowledgeImage,
    KnowledgeSource,
    Provider,
    RequestRecord,
    StageUsage,
)
from scb_core.llm import PriceTable, UsageRecorder
from scb_core.pipeline import (
    CallAverages,
    CostCalculator,
    ModelSetup,
    PricedModel,
    StageAverages,
    TrafficProfile,
)
from scb_core.pipeline import OutcomeMix as CoreOutcomeMix
from sqlalchemy import Select, and_, case, func, or_, select

from ..errors import BadRequest, NotFound, ValidationFailed
from ..ports import AbuseInspector, Clock
from ..schemas.common import Page, PageParams
from ..schemas.lab import (
    ActualQuery,
    ActualSpendOut,
    CalculatorOut,
    CalculatorRequest,
    CapRow,
    SetupCost,
    SpendRow,
    SpendSummary,
    StageAverage,
    StageTokens,
    TokenAveragesOut,
    TopSession,
)
from ..schemas.lab import StageCost as CalcStageCost
from ..schemas.providers import (
    BotSpend,
    OverviewBucket,
    OverviewOut,
    OverviewPending,
    OverviewSpend,
    OverviewTotals,
)
from ..schemas.security import (
    BanOut,
    BanSignalOut,
    ExemptionOut,
    RequestFilter,
    RequestRow,
    RequestTotals,
    ScoreHistoryOut,
    StageUsageOut,
)
from .paging import OffsetPager

logger = logging.getLogger(__name__)

# Which request labels count as which outcome in the cost analysis.
OUTCOME_LABELS: dict[str, tuple[str, ...]] = {
    "answered": ("answered", "pleasantry"),
    "refused": ("not_in_knowledge", "injection", "abusive"),
    "deflected": ("off_topic", "sensitive"),
}
ABUSE_LABELS = ("injection", "abusive")


def ban_reference(ban_id: UUID) -> str:
    """The code a banned visitor sees and can quote; same as `ActiveBan.reference`."""
    return f"B-{ban_id.hex[:8].upper()}"


def signals_out(raw: Iterable[object]) -> list[BanSignalOut]:
    """Stored signal dicts as API rows; a malformed entry is skipped, not a 500."""
    out: list[BanSignalOut] = []
    for item in raw:
        try:
            out.append(BanSignalOut.model_validate(item))
        except ValidationError:
            logger.warning("skipping a malformed ban signal")
    return out


class SqlRequestLogService:
    """The searchable request log and per-address score history."""

    HISTORY_LIMIT = 200

    def __init__(self, database: Database, clock: Clock, guard: AbuseInspector) -> None:
        self._db = database
        self._clock = clock
        self._guard = guard

    @staticmethod
    def _usage(row: StageUsage) -> StageUsageOut:
        return StageUsageOut(
            stage=row.stage.value,
            provider_kind=row.provider_kind,
            model_name=row.model_name,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            cache_read_tokens=row.cache_read_tokens,
            cache_write_tokens=row.cache_write_tokens,
            model_requests=row.model_requests,
            tool_calls=row.tool_calls,
            cost_usd=row.cost_usd,
            latency_ms=row.latency_ms,
            is_test=row.is_test,
        )

    @staticmethod
    def _row(
        r: RequestRecord, bot_name: str | None, usage: list[StageUsageOut], totals: RequestTotals
    ) -> RequestRow:
        return RequestRow(
            id=r.id,
            at=r.at,
            bot_id=r.bot_id,
            bot_name=bot_name,
            session_id=r.session_id,
            ip=str(r.ip) if r.ip else None,
            ip_hash=r.ip_hash,
            country=r.country,
            kind=r.kind.value,
            label=r.label,
            event=r.event,
            message=r.message,
            reply=r.reply,
            outcome=r.outcome,
            score_delta=r.score_delta,
            details=r.details,
            usage=usage,
            totals=totals,
        )

    def _filtered(self, flt: RequestFilter) -> Select[Any]:
        query: Any = select(RequestRecord, Bot.name).outerjoin(Bot, Bot.id == RequestRecord.bot_id)
        R = RequestRecord
        conditions = []
        if flt.bot_id:
            conditions.append(R.bot_id == flt.bot_id)
        if flt.kind:
            conditions.append(R.kind == RequestKind(flt.kind))
        for column, value in (
            (R.label, flt.label),
            (R.event, flt.event),
            (R.outcome, flt.outcome),
            (R.ip_hash, flt.ip_hash),
            (R.session_id, flt.session_id),
            (R.country, flt.country.upper() if flt.country else None),
        ):
            if value:
                conditions.append(column == value)
        if flt.event_prefix:
            conditions.append(R.event.startswith(flt.event_prefix, autoescape=True))
        if flt.ip:
            conditions.append(func.host(R.ip) == flt.ip)
        if flt.q:
            conditions.append(
                or_(
                    R.message.icontains(flt.q, autoescape=True),
                    R.reply.icontains(flt.q, autoescape=True),
                )
            )
        if flt.from_:
            conditions.append(R.at >= flt.from_)
        if flt.to:
            conditions.append(R.at <= flt.to)
        if flt.min_score_delta is not None:
            conditions.append(R.score_delta >= flt.min_score_delta)
        return cast(Select[Any], query.where(and_(*conditions)) if conditions else query)

    async def list(self, flt: RequestFilter, page: PageParams) -> Page[RequestRow]:
        query = self._filtered(flt).order_by(RequestRecord.id.desc())
        if page.cursor is not None:
            if not page.cursor.isdigit():
                raise BadRequest("The cursor is not valid.")
            query = query.where(RequestRecord.id < int(page.cursor))
        async with self._db.session() as s:
            rows = list((await s.execute(query.limit(page.limit + 1))).all())
            more = len(rows) > page.limit
            rows = rows[: page.limit]
            totals = await self._totals(s, [r.id for r, _ in rows])
        items = [self._row(r, name, [], totals.get(r.id, RequestTotals())) for r, name in rows]
        cursor = str(rows[-1][0].id) if more and rows else None
        return Page[RequestRow](items=items, next_cursor=cursor)

    @staticmethod
    async def _totals(s: Any, ids: builtins.list[int]) -> dict[int, RequestTotals]:
        if not ids:
            return {}
        sums = await s.execute(
            select(
                StageUsage.request_id,
                func.coalesce(func.sum(StageUsage.input_tokens), 0),
                func.coalesce(func.sum(StageUsage.output_tokens), 0),
                func.coalesce(func.sum(StageUsage.cost_usd), 0),
                func.coalesce(func.sum(StageUsage.latency_ms), 0),
            )
            .where(StageUsage.request_id.in_(ids))
            .group_by(StageUsage.request_id)
        )
        return {
            rid: RequestTotals(
                input_tokens=int(i), output_tokens=int(o), cost_usd=Decimal(c), latency_ms=int(ms)
            )
            for rid, i, o, c, ms in sums.all()
        }

    async def get(self, request_id: int) -> RequestRow:
        async with self._db.session() as s:
            found = (
                await s.execute(
                    select(RequestRecord, Bot.name)
                    .outerjoin(Bot, Bot.id == RequestRecord.bot_id)
                    .where(RequestRecord.id == request_id)
                )
            ).first()
            if found is None:
                raise NotFound("Request not found.")
            usage = list(
                await s.scalars(
                    select(StageUsage)
                    .where(StageUsage.request_id == request_id)
                    .order_by(StageUsage.id)
                )
            )
            totals = (await self._totals(s, [request_id])).get(request_id, RequestTotals())
        record, name = found
        return self._row(record, name, [self._usage(u) for u in usage], totals)

    async def score_history(self, ip_hash: str) -> ScoreHistoryOut:
        async with self._db.session() as s:
            events = list(
                (
                    await s.execute(
                        select(RequestRecord, Bot.name)
                        .outerjoin(Bot, Bot.id == RequestRecord.bot_id)
                        .where(
                            RequestRecord.ip_hash == ip_hash,
                            RequestRecord.kind == RequestKind.SECURITY,
                            RequestRecord.score_delta != 0,
                        )
                        .order_by(RequestRecord.id.desc())
                        .limit(self.HISTORY_LIMIT)
                    )
                ).all()
            )
        why = await self._guard.explain(ip_hash)
        return ScoreHistoryOut(
            ip_hash=ip_hash,
            current_score=round(why.score, 2),
            state=why.state,
            hard_points=round(why.hard_points, 2),
            medium_events=why.medium_events,
            good_replies=why.good_replies,
            trusted=why.trusted,
            signals=signals_out(sig.model_dump(mode="json") for sig in why.signals),
            events=[self._row(r, n, [], RequestTotals()) for r, n in events],
        )


class SqlOverviewService:
    """Numbers for the overview page."""

    RANGES: ClassVar[dict[str, timedelta]] = {
        "24h": timedelta(hours=24),
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
    }

    def __init__(self, database: Database, clock: Clock) -> None:
        self._db = database
        self._clock = clock

    async def overview(self, range_: str, bot_id: UUID | None) -> OverviewOut:
        now = self._clock.now()
        since = now - self.RANGES[range_]
        unit = "hour" if range_ == "24h" else "day"
        R = RequestRecord
        bucket = func.date_trunc(unit, R.at)
        scope = [R.at >= since] + ([R.bot_id == bot_id] if bot_id else [])
        async with self._db.session() as s:
            rows = (
                await s.execute(
                    select(
                        bucket,
                        R.kind,
                        R.label,
                        R.outcome,
                        func.count(),
                    )
                    .where(*scope)
                    .group_by(bucket, R.kind, R.label, R.outcome)
                    .order_by(bucket)
                )
            ).all()
            # Successful verifications are not logged one by one, so count the
            # distinct sessions that sent a message (a lower bound).
            chats = and_(*scope, R.kind == RequestKind.CHAT, R.session_id.is_not(None))
            sessions = await s.execute(
                select(bucket, func.count(func.distinct(R.session_id)))
                .where(chats)
                .group_by(bucket)
            )
            per_bucket: dict[datetime, int] = {at: int(n) for at, n in sessions.all()}
            total_sessions = await s.scalar(
                select(func.count(func.distinct(R.session_id))).where(chats)
            )
            spend = await self._spend(s, now, bot_id)
            pending = await self._pending(s, bot_id)
        out = self._assemble(range_, rows, spend, pending)
        for b in out.series:
            b.verifications = int(per_bucket.get(datetime.fromisoformat(b.bucket), 0))
        out.totals.verifications = int(total_sessions or 0)
        return out

    @staticmethod
    def _assemble(
        range_: str, rows: Any, spend: OverviewSpend, pending: OverviewPending
    ) -> OverviewOut:
        buckets: dict[datetime, OverviewBucket] = {}
        totals = dict(messages=0, answered=0, deflected=0, blocked=0, verifications=0)
        for at, kind, label, outcome, count in rows:
            b = buckets.setdefault(
                at, OverviewBucket(bucket=at.isoformat(), by_label={}, verifications=0, blocks=0)
            )
            if kind is RequestKind.CHAT:
                name = label or "unknown"
                b.by_label[name] = b.by_label.get(name, 0) + count
                totals["messages"] += count
                totals["answered"] += count if label == "answered" else 0
                totals["deflected"] += count if label in OUTCOME_LABELS["deflected"] else 0
            else:
                if outcome == "blocked":
                    b.blocks += count
                    totals["blocked"] += count
        return OverviewOut(
            range=range_,
            series=list(buckets.values()),
            totals=OverviewTotals(**totals),
            spend=spend,
            pending=pending,
        )

    @staticmethod
    async def _spend(s: Any, now: datetime, bot_id: UUID | None) -> OverviewSpend:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        per_bot = (
            await s.execute(
                select(
                    Bot.id, Bot.name, Bot.config, func.coalesce(func.sum(StageUsage.cost_usd), 0)
                )
                .outerjoin(
                    StageUsage,
                    and_(
                        StageUsage.bot_id == Bot.id,
                        StageUsage.created_at >= start,
                        StageUsage.is_test.is_(False),
                    ),
                )
                .where(*([Bot.id == bot_id] if bot_id else []))
                .group_by(Bot.id)
                .order_by(Bot.name)
            )
        ).all()
        rows = [
            BotSpend(
                bot_id=i,
                name=n,
                today_usd=Decimal(spent),
                cap_usd=Decimal(str(cfg.get("limits", {}).get("daily_spend_cap_usd", "2.00"))),
            )
            for i, n, cfg, spent in per_bot
        ]
        return OverviewSpend(today_usd=sum((r.today_usd for r in rows), Decimal(0)), per_bot=rows)

    @staticmethod
    async def _pending(s: Any, bot_id: UUID | None) -> OverviewPending:
        def scoped(query: Select[Any], column: Any) -> Select[Any]:
            return query.where(column == bot_id) if bot_id else query

        held_chunks = await s.scalar(
            scoped(
                select(func.count())
                .select_from(KnowledgeChunk)
                .where(KnowledgeChunk.state == ItemState.HELD),
                KnowledgeChunk.bot_id,
            )
        )
        held_images = await s.scalar(
            scoped(
                select(func.count())
                .select_from(KnowledgeImage)
                .where(KnowledgeImage.state == ItemState.HELD),
                KnowledgeImage.bot_id,
            )
        )
        failed = await s.scalar(
            scoped(
                select(func.count())
                .select_from(KnowledgeSource)
                .where(KnowledgeSource.status == SourceStatus.FAILED),
                KnowledgeSource.bot_id,
            )
        )
        review = await s.scalar(
            select(func.count()).select_from(Ban).where(*SqlBanReader.PERMANENT_REVIEW)
        )
        return OverviewPending(
            held_items=int(held_chunks or 0) + int(held_images or 0),
            permanent_review=int(review or 0),
            failed_sources=int(failed or 0),
        )


class SqlBanReader:
    """Ban and exemption listings. Changes go through the gateway's ban service."""

    PERMANENT_REVIEW = (
        Ban.flagged_for_permanent.is_(True),
        Ban.kind != BanKind.PERMANENT,
        Ban.lifted_at.is_(None),
    )

    def __init__(self, database: Database, clock: Clock) -> None:
        self._db = database
        self._clock = clock

    def _out(self, row: Ban) -> BanOut:
        now = self._clock.now()
        active = (
            row.lifted_at is None
            and row.starts_at <= now
            and (row.ends_at is None or row.ends_at > now)
        )
        return BanOut(
            id=row.id,
            reference=ban_reference(row.id),
            network=str(row.network),
            ip_hash=row.ip_hash,
            scope=row.scope.value,
            bot_id=row.bot_id,
            kind=row.kind.value,
            reason=row.reason,
            starts_at=row.starts_at,
            ends_at=row.ends_at,
            created_by=row.created_by,
            flagged_for_permanent=row.flagged_for_permanent,
            evidence_request_ids=list(row.evidence_request_ids),
            lifted_at=row.lifted_at,
            active=active,
            # Columns added by migration v0008 (graded bans).
            signals=signals_out(getattr(row, "signals", None) or []),
            false_positive=bool(getattr(row, "false_positive", False)),
            lift_note=getattr(row, "lift_note", None),
        )

    async def list_bans(
        self, status: str, scope: str | None, bot_id: UUID | None, page: PageParams
    ) -> Page[BanOut]:
        now = self._clock.now()
        live = and_(
            Ban.lifted_at.is_(None),
            Ban.starts_at <= now,
            or_(Ban.ends_at.is_(None), Ban.ends_at > now),
        )
        query = select(Ban).order_by(Ban.starts_at.desc(), Ban.id)
        if status == "active":
            query = query.where(live)
        elif status == "past":
            query = query.where(~live)
        if scope:
            query = query.where(Ban.scope == BanScope(scope))
        if bot_id:
            query = query.where(Ban.bot_id == bot_id)
        query = query.offset(OffsetPager.start(page)).limit(page.limit + 1)
        async with self._db.session() as s:
            return OffsetPager.build([self._out(r) for r in await s.scalars(query)], page)

    async def permanent_review(self, page: PageParams) -> Page[BanOut]:
        query = (
            select(Ban)
            .where(*self.PERMANENT_REVIEW)
            .order_by(Ban.starts_at.desc(), Ban.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            return OffsetPager.build([self._out(r) for r in await s.scalars(query)], page)

    async def get(self, ban_id: UUID) -> BanOut:
        async with self._db.session() as s:
            row = await s.get(Ban, ban_id)
        if row is None:
            raise NotFound("Ban not found.")
        return self._out(row)

    async def list_exemptions(self, page: PageParams) -> Page[ExemptionOut]:
        query = (
            select(IpExemption)
            .order_by(IpExemption.created_at, IpExemption.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            rows = [
                ExemptionOut(
                    id=r.id,
                    network=str(r.network),
                    note=r.note,
                    created_by=r.created_by,
                    created_at=r.created_at,
                )
                for r in await s.scalars(query)
            ]
        return OffsetPager.build(rows, page)

    async def get_exemption(self, exemption_id: UUID) -> ExemptionOut:
        page = await self.list_exemptions(PageParams(limit=200))
        for item in page.items:
            if item.id == exemption_id:
                return item
        raise NotFound("Exemption not found.")


class SqlCostService:
    """Actual spend, token averages, and the what-if calculator.

    The calculator is the pipeline's `CostCalculator`, priced from the same
    price table (plus genai-prices defaults) the pipeline uses for spend.
    """

    MIN_TRAFFIC_SAMPLES = 50
    TOP_SESSIONS = 10
    MAX_DAYS = 366

    def __init__(self, database: Database, clock: Clock, prices: PriceTable) -> None:
        self._db = database
        self._clock = clock
        self._prices = prices

    @staticmethod
    def _outcome_case() -> Any:
        label = RequestRecord.label
        return case(
            (label.in_(OUTCOME_LABELS["answered"]), "answered"),
            (label.in_(OUTCOME_LABELS["refused"]), "refused"),
            (label.in_(OUTCOME_LABELS["deflected"]), "deflected"),
            else_="blocked",
        )

    async def actual(self, query: ActualQuery) -> ActualSpendOut:
        now = self._clock.now()
        end = query.to or now
        start = query.from_ or end - timedelta(days=30)
        if start >= end or end - start > timedelta(days=self.MAX_DAYS):
            raise BadRequest(f"Pick a range of at most {self.MAX_DAYS} days.")
        U = StageUsage
        conditions = [U.created_at >= start, U.created_at <= end]
        if query.bot_id:
            conditions.append(U.bot_id == query.bot_id)
        if not query.include_tests:
            conditions.append(U.is_test.is_(False))
        groupers: dict[str, tuple[Any, Any]] = {
            "bot": (U.bot_id, Bot.name),
            "day": (func.date_trunc("day", U.created_at), func.date_trunc("day", U.created_at)),
            "stage": (U.stage, U.stage),
            "model": (U.model_name, U.model_name),
            "outcome": (self._outcome_case(), self._outcome_case()),
        }
        key, label = groupers[query.group_by]
        base = select(
            key,
            label,
            func.count(func.distinct(U.request_id)),
            func.coalesce(func.sum(U.input_tokens), 0),
            func.coalesce(func.sum(U.output_tokens), 0),
            func.coalesce(func.sum(U.cost_usd), 0),
        ).select_from(U)
        if query.group_by == "bot":
            base = base.join(Bot, Bot.id == U.bot_id)
        if query.group_by == "outcome":
            base = base.outerjoin(RequestRecord, RequestRecord.id == U.request_id)
        stmt = base.where(*conditions).group_by(key, label).order_by(func.sum(U.cost_usd).desc())
        async with self._db.session() as s:
            rows = (await s.execute(stmt)).all()
            summary = await self._summary(s, conditions)
            cap = await self._caps(s, now, query.bot_id)
            sessions = await self._top_sessions(s, conditions)
            unpriced = await self._unpriced(s, conditions)
        return ActualSpendOut(
            group_by=query.group_by,
            from_=start,
            to=end,
            rows=[
                SpendRow(
                    key=str(getattr(k, "value", k)),
                    label=str(getattr(lab, "value", lab)),
                    messages=int(msgs),
                    input_tokens=int(i),
                    output_tokens=int(o),
                    cost_usd=Decimal(c),
                )
                for k, lab, msgs, i, o, c in rows
            ],
            summary=summary,
            cap=cap,
            top_sessions=sessions,
            unpriced_models=unpriced,
        )

    async def _summary(self, s: Any, conditions: list[Any]) -> SpendSummary:
        U, R = StageUsage, RequestRecord
        rows = (
            await s.execute(
                select(
                    R.label,
                    func.count(func.distinct(U.request_id)),
                    func.coalesce(func.sum(U.cost_usd), 0),
                )
                .select_from(U)
                .outerjoin(R, R.id == U.request_id)
                .where(*conditions)
                .group_by(R.label)
            )
        ).all()
        total = sum((Decimal(c) for _, _, c in rows), Decimal(0))
        spend = {label: Decimal(c) for label, _, c in rows}
        answered_msgs = sum(n for label, n, _ in rows if label == "answered")
        answered_cost = spend.get("answered", Decimal(0))

        def share(labels: tuple[str, ...]) -> float:
            part = sum((spend.get(x, Decimal(0)) for x in labels), Decimal(0))
            return float(part / total) if total else 0.0

        return SpendSummary(
            total_usd=total,
            answered_messages=int(answered_msgs),
            cost_per_answered_usd=(answered_cost / answered_msgs) if answered_msgs else None,
            refusal_share=share(OUTCOME_LABELS["refused"]),
            abuse_share=share(ABUSE_LABELS),
        )

    @staticmethod
    async def _caps(s: Any, now: datetime, bot_id: UUID | None) -> list[CapRow]:
        out = await SqlOverviewService._spend(s, now, bot_id)
        return [
            CapRow(bot_id=b.bot_id, name=b.name, spent_today_usd=b.today_usd, cap_usd=b.cap_usd)
            for b in out.per_bot
        ]

    async def _top_sessions(self, s: Any, conditions: list[Any]) -> list[TopSession]:
        U, R = StageUsage, RequestRecord
        rows = (
            await s.execute(
                select(
                    R.session_id,
                    U.bot_id,
                    func.count(func.distinct(U.request_id)),
                    func.sum(U.cost_usd),
                )
                .select_from(U)
                .join(R, R.id == U.request_id)
                .where(*conditions, R.session_id.is_not(None))
                .group_by(R.session_id, U.bot_id)
                .order_by(func.sum(U.cost_usd).desc())
                .limit(self.TOP_SESSIONS)
            )
        ).all()
        return [
            TopSession(session_id=sid, bot_id=b, messages=int(n), cost_usd=Decimal(c))
            for sid, b, n, c in rows
        ]

    async def _unpriced(self, s: Any, conditions: list[Any]) -> list[str]:
        """Models that ran with no price, by the same lookup the pipeline charges with."""
        U = StageUsage
        rows = await s.execute(
            select(U.provider_kind, U.model_name)
            .where(*conditions, U.provider_kind != UsageRecorder.LOCAL)
            .distinct()
            .order_by(U.provider_kind, U.model_name)
        )
        book = await self._prices.book()
        return [f"{kind}/{model}" for kind, model in rows.all() if book.price(kind, model) is None]

    async def token_averages(self, bot_id: UUID | None) -> TokenAveragesOut:
        """Per-stage averages per model request, from rows that made a request.

        Tokens are divided by the requests behind them, and `model_requests` is
        the average per stage run, matching what the calculator multiplies.
        """
        U = StageUsage
        out: list[StageAverage] = []
        async with self._db.session() as s:
            for stage in ("answer", "judge", "embed_query"):
                choice: StageAverage | None = None
                for is_test, source in ((False, "traffic"), (True, "tests")):
                    row = (
                        await s.execute(
                            select(
                                func.count(),
                                func.coalesce(func.sum(U.input_tokens), 0),
                                func.coalesce(func.sum(U.output_tokens), 0),
                                func.coalesce(func.sum(U.cache_read_tokens), 0),
                                func.coalesce(func.sum(U.model_requests), 0),
                            ).where(
                                U.stage == UsageStage(stage),
                                U.is_test.is_(is_test),
                                U.model_requests > 0,
                                *([U.bot_id == bot_id] if bot_id else []),
                            )
                        )
                    ).one()
                    n, requests = int(row[0]), int(row[4])
                    enough = n >= self.MIN_TRAFFIC_SAMPLES if not is_test else n > 0
                    if enough:
                        choice = StageAverage(
                            stage=stage,
                            input_tokens=round(int(row[1]) / requests),
                            output_tokens=round(int(row[2]) / requests),
                            cache_read_tokens=round(int(row[3]) / requests),
                            model_requests=round(requests / n, 2),
                            source=source,
                            samples=n,
                        )
                        break
                out.append(
                    choice
                    or StageAverage(
                        stage=stage,
                        input_tokens=0,
                        output_tokens=0,
                        cache_read_tokens=0,
                        model_requests=0,
                        source="none",
                        samples=0,
                    )
                )
        return TokenAveragesOut(stages=out)

    async def calculate(self, body: CalculatorRequest) -> CalculatorOut:
        """What-if cost per setup, in the order sent (the first is "current")."""
        kinds = await self._provider_kinds(body)
        calculator = CostCalculator(await self._prices.book())
        mix = body.outcome_mix
        profile = TrafficProfile(
            conversations_per_day=Decimal(str(body.conversations_per_day)),
            messages_per_conversation=Decimal(str(body.messages_per_conversation)),
            mix=CoreOutcomeMix(
                answered=Decimal(str(mix.answered)),
                refused=Decimal(str(mix.refused)),
                pleasantry=Decimal(str(mix.pleasantry)),
                blocked=Decimal(str(mix.blocked)),
            ),
        )
        averages = StageAverages(
            answer=self._call(body.stage_tokens.answer),
            judge=self._call(body.stage_tokens.judge),
            judge_rate=Decimal(1),
        )

        def priced(ref: ModelRef | None) -> PricedModel | None:
            if ref is None:
                return None
            return PricedModel(provider_kind=kinds[ref.provider_id], model_name=ref.model_name)

        out = []
        for setup in body.setups:
            estimate = calculator.estimate(
                profile,
                ModelSetup(
                    name=setup.label,
                    answer=priced(setup.models.answer),
                    judge=priced(setup.models.judge),
                ),
                averages,
                body.daily_cap_usd,
            )
            out.append(
                SetupCost(
                    label=setup.label,
                    cost_per_message_usd=estimate.per_message,
                    cost_per_conversation_usd=estimate.per_conversation,
                    cost_per_day_usd=estimate.per_day,
                    cost_per_month_usd=estimate.per_month,
                    per_stage=[
                        CalcStageCost(
                            stage=st.stage.value,
                            model_name=st.model_name,
                            cost_per_call_usd=st.per_call,
                            share=float(st.share),
                        )
                        for st in estimate.stages
                    ],
                    conversations_per_day_at_cap=(
                        None
                        if estimate.conversations_per_day_under_cap is None
                        else float(estimate.conversations_per_day_under_cap)
                    ),
                    unpriced=estimate.missing_prices,
                )
            )
        return CalculatorOut(setups=out)

    async def _provider_kinds(self, body: CalculatorRequest) -> dict[UUID, ProviderKind]:
        wanted = {
            ref.provider_id
            for setup in body.setups
            for ref in (setup.models.answer, setup.models.judge)
            if ref is not None
        }
        async with self._db.session() as s:
            rows = await s.execute(
                select(Provider.id, Provider.kind).where(Provider.id.in_(wanted))
            )
            kinds = {pid: ProviderKind(kind) for pid, kind in rows.all()}
        if wanted - set(kinds):
            raise ValidationFailed(
                "A setup refers to a provider that does not exist.",
                fields=[{"path": "body.setups", "message": "unknown provider"}],
            )
        return kinds

    @staticmethod
    def _call(tokens: StageTokens) -> CallAverages:
        return CallAverages(
            input_tokens=Decimal(tokens.input_tokens),
            output_tokens=Decimal(tokens.output_tokens),
            cache_read_tokens=Decimal(tokens.cache_read_tokens),
            model_requests=Decimal(str(tokens.model_requests)),
        )
