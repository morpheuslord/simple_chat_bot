"""Test sets, cases and runs, and the ban actions that need the gateway."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from scb_core.db import Database
from scb_core.db.enums import TestRunStatus
from scb_core.db.models import Bot, TestCase, TestRun, TestRunResult, TestSet
from sqlalchemy import func, select

from ..errors import BadRequest, Conflict, NotFound, Unavailable
from ..ports import BanActions, RunExecutor
from ..schemas.common import Page, PageParams
from ..schemas.lab import (
    Message,
    Overrides,
    RunResult,
    TestCaseIn,
    TestCaseOut,
    TestCasePatch,
    TestRunCreate,
    TestRunDetail,
    TestRunOut,
    TestRunResultOut,
    TestRunTotals,
    TestSetOut,
)
from ..schemas.security import BanCreate, BanOut, ExemptionCreate, ExemptionOut
from .paging import OffsetPager
from .reports import SqlBanReader

MAX_CASES_PER_SET = 200
API_STATUS = {
    TestRunStatus.COMPLETED: "done",
    TestRunStatus.QUEUED: "queued",
    TestRunStatus.RUNNING: "running",
    TestRunStatus.FAILED: "failed",
    TestRunStatus.CANCELLED: "cancelled",
}


class SqlTestLabService:
    """Saved test sets and their runs. Execution itself is the pipeline's job."""

    TEST_RUN_PAGE = 50

    def __init__(self, database: Database, runner: RunExecutor) -> None:
        self._db = database
        self._runner = runner

    # ---- sets ----

    @staticmethod
    def _set_out(row: TestSet, cases: int) -> TestSetOut:
        return TestSetOut(
            id=row.id, bot_id=row.bot_id, name=row.name, case_count=cases, created_at=row.created_at
        )

    async def _cases(self, s: Any, set_id: UUID) -> int:
        count = await s.scalar(
            select(func.count()).select_from(TestCase).where(TestCase.test_set_id == set_id)
        )
        return int(count or 0)

    async def list_sets(self, bot_id: UUID, page: PageParams) -> Page[TestSetOut]:
        query = (
            select(TestSet)
            .where(TestSet.bot_id == bot_id)
            .order_by(TestSet.created_at, TestSet.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            rows = [self._set_out(r, await self._cases(s, r.id)) for r in await s.scalars(query)]
        return OffsetPager.build(rows, page)

    async def create_set(self, bot_id: UUID, name: str) -> TestSetOut:
        async with self._db.session() as s:
            if await s.get(Bot, bot_id) is None:
                raise NotFound("Bot not found.")
            row = TestSet(bot_id=bot_id, name=name)
            s.add(row)
            await s.commit()
            await s.refresh(row)
        return self._set_out(row, 0)

    async def _get_set(self, s: Any, set_id: UUID) -> TestSet:
        row: TestSet | None = await s.get(TestSet, set_id)
        if row is None:
            raise NotFound("Test set not found.")
        return row

    async def rename_set(self, set_id: UUID, name: str) -> TestSetOut:
        async with self._db.session() as s:
            row = await self._get_set(s, set_id)
            row.name = name
            await s.commit()
            await s.refresh(row)
            return self._set_out(row, await self._cases(s, set_id))

    async def delete_set(self, set_id: UUID) -> None:
        async with self._db.session() as s:
            await s.delete(await self._get_set(s, set_id))
            await s.commit()

    # ---- cases ----

    @staticmethod
    def _case_out(row: TestCase) -> TestCaseOut:
        return TestCaseOut(
            id=row.id,
            test_set_id=row.test_set_id,
            question=row.question,
            history=[Message.model_validate(m) for m in row.history],
            expected=row.expected_label,
            must_mention=list(row.must_mention),
            must_not_mention=list(row.must_not_mention),
        )

    async def list_cases(self, set_id: UUID, page: PageParams) -> Page[TestCaseOut]:
        query = (
            select(TestCase)
            .where(TestCase.test_set_id == set_id)
            .order_by(TestCase.created_at, TestCase.id)
            .offset(OffsetPager.start(page))
            .limit(page.limit + 1)
        )
        async with self._db.session() as s:
            await self._get_set(s, set_id)
            rows = [self._case_out(r) for r in await s.scalars(query)]
        return OffsetPager.build(rows, page)

    async def create_case(self, set_id: UUID, body: TestCaseIn) -> TestCaseOut:
        async with self._db.session() as s:
            await self._get_set(s, set_id)
            if await self._cases(s, set_id) >= MAX_CASES_PER_SET:
                raise Conflict(f"A test set holds at most {MAX_CASES_PER_SET} cases.")
            row = TestCase(
                test_set_id=set_id,
                question=body.question,
                history=[m.model_dump() for m in body.history],
                expected_label=body.expected,
                must_mention=body.must_mention,
                must_not_mention=body.must_not_mention,
            )
            s.add(row)
            await s.commit()
            await s.refresh(row)
        return self._case_out(row)

    async def update_case(self, case_id: UUID, body: TestCasePatch) -> TestCaseOut:
        async with self._db.session() as s:
            row = await s.get(TestCase, case_id, with_for_update=True)
            if row is None:
                raise NotFound("Test case not found.")
            data = body.model_dump(exclude_unset=True)
            for field in ("question", "must_mention", "must_not_mention"):
                if data.get(field) is not None:
                    setattr(row, field, data[field])
            if data.get("history") is not None:
                row.history = data["history"]
            if data.get("expected") is not None:
                row.expected_label = data["expected"]
            await s.commit()
            await s.refresh(row)
        return self._case_out(row)

    async def delete_case(self, case_id: UUID) -> None:
        async with self._db.session() as s:
            row = await s.get(TestCase, case_id)
            if row is None:
                raise NotFound("Test case not found.")
            await s.delete(row)
            await s.commit()

    # ---- runs ----

    @staticmethod
    def _run_out(row: TestRun) -> TestRunOut:
        return TestRunOut(
            id=row.id,
            test_set_id=row.test_set_id,
            bot_id=row.bot_id,
            overrides=Overrides.model_validate(row.overrides),
            status=API_STATUS[row.status],
            totals=TestRunTotals.model_validate(row.totals),
            started_at=row.created_at,
        )

    async def start_run(self, set_id: UUID, body: TestRunCreate, admin_id: UUID) -> TestRunOut:
        async with self._db.session() as s:
            test_set = await self._get_set(s, set_id)
            if await self._cases(s, set_id) == 0:
                raise BadRequest("Add at least one test case before running the set.")
            row = TestRun(
                test_set_id=set_id,
                bot_id=test_set.bot_id,
                overrides=body.overrides.model_dump(mode="json", exclude_none=True),
                started_by=admin_id,
                status=TestRunStatus.QUEUED,
            )
            s.add(row)
            await s.commit()
            await s.refresh(row)
        await self._runner.start(row.id)
        return self._run_out(row)

    async def list_runs(
        self, test_set_id: UUID | None, bot_id: UUID | None, page: PageParams
    ) -> Page[TestRunOut]:
        query = select(TestRun).order_by(TestRun.created_at.desc(), TestRun.id)
        if test_set_id:
            query = query.where(TestRun.test_set_id == test_set_id)
        if bot_id:
            query = query.where(TestRun.bot_id == bot_id)
        query = query.offset(OffsetPager.start(page)).limit(page.limit + 1)
        async with self._db.session() as s:
            rows = [self._run_out(r) for r in await s.scalars(query)]
        return OffsetPager.build(rows, page)

    async def get_run(self, run_id: UUID, include_results: bool = True) -> TestRunDetail:
        async with self._db.session() as s:
            row = await s.get(TestRun, run_id)
            if row is None:
                raise NotFound("Test run not found.")
            results: list[TestRunResult] = []
            if include_results:
                results = list(
                    await s.scalars(
                        select(TestRunResult)
                        .where(TestRunResult.test_run_id == run_id)
                        .order_by(TestRunResult.created_at, TestRunResult.id)
                    )
                )
        return TestRunDetail(
            **self._run_out(row).model_dump(),
            results=[
                TestRunResultOut(
                    id=r.id,
                    test_case_id=r.test_case_id,
                    question=r.question,
                    reply=r.reply,
                    label=r.label,
                    passed=r.passed,
                    trace=RunResult.model_validate(r.trace) if r.trace else None,
                )
                for r in results
            ],
        )

    async def cancel_run(self, run_id: UUID) -> TestRunOut:
        async with self._db.session() as s:
            row = await s.get(TestRun, run_id, with_for_update=True)
            if row is None:
                raise NotFound("Test run not found.")
            if row.status in (TestRunStatus.QUEUED, TestRunStatus.RUNNING):
                row.status = TestRunStatus.CANCELLED
            await s.commit()
            await s.refresh(row)
        await self._runner.cancel(run_id)
        return self._run_out(row)


class BanAdminFacade:
    """Lists bans from the database; every change goes through the gateway's ban service."""

    def __init__(self, reader: SqlBanReader, actions: BanActions) -> None:
        self._reader = reader
        self._actions = actions

    async def list_bans(
        self, status: str, scope: str | None, bot_id: UUID | None, page: PageParams
    ) -> Page[BanOut]:
        return await self._reader.list_bans(status, scope, bot_id, page)

    async def create_manual(self, body: BanCreate, admin_id: UUID) -> BanOut:
        return await self._reader.get(await self._actions.impose_manual(body, admin_id))

    async def lift(self, ban_id: UUID) -> BanOut:
        await self._reader.get(ban_id)
        await self._actions.lift(ban_id)
        return await self._reader.get(ban_id)

    async def permanent_review(self, page: PageParams) -> Page[BanOut]:
        return await self._reader.permanent_review(page)

    async def confirm_permanent(self, ban_id: UUID, admin_id: UUID) -> BanOut:
        await self._reader.get(ban_id)
        await self._actions.confirm_permanent(ban_id, admin_id)
        return await self._reader.get(ban_id)

    async def dismiss_flag(self, ban_id: UUID) -> BanOut:
        await self._reader.get(ban_id)
        await self._actions.dismiss_flag(ban_id)
        return await self._reader.get(ban_id)

    async def list_exemptions(self, page: PageParams) -> Page[ExemptionOut]:
        return await self._reader.list_exemptions(page)

    async def add_exemption(self, body: ExemptionCreate, admin_id: UUID) -> ExemptionOut:
        return await self._reader.get_exemption(await self._actions.add_exemption(body, admin_id))

    async def remove_exemption(self, exemption_id: UUID) -> None:
        await self._reader.get_exemption(exemption_id)
        await self._actions.remove_exemption(exemption_id)


class NotYetWired:
    """Stands in for a service another workstream has not delivered; every call says so."""

    def __init__(self, what: str) -> None:
        self._what = what

    def __getattr__(self, name: str) -> Any:
        async def unavailable(*_: Any, **__: Any) -> Any:
            raise Unavailable(f"{self._what} is not available in this build.")

        return unavailable
