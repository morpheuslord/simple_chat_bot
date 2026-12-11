"""The model playground and test-set runs, on the real answer pipeline in test mode."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, ClassVar
from uuid import UUID

from scb_core.bots import BotRepository, BotView
from scb_core.db import Database
from scb_core.db.enums import TestRunStatus
from scb_core.db.models import TestCase, TestRun, TestRunResult
from scb_core.llm import StageUsageWriter
from scb_core.pipeline import (
    ChatReply,
    ChatTurn,
    ConversationHistory,
    DailySpendLedger,
    Responder,
    StageOverrides,
)
from sqlalchemy import select, update

from ..errors import AdminError, NotFound, TestCapReached
from ..schemas.lab import (
    Checks,
    CompareEntry,
    CompareOut,
    Message,
    Overrides,
    PlaygroundCompare,
    PlaygroundRun,
    RunResult,
    RunTotals,
    SearchPassage,
    SearchTrace,
    TestRunTotals,
)
from ..schemas.security import StageUsageOut
from .knowledge import SqlKnowledgeService

logger = logging.getLogger(__name__)


class TestModeRunner:
    """Runs one conversation through the pipeline in test mode.

    The bot's saved models can be overridden per stage. The test spend cap
    is checked first, usage is stored with `is_test=true` (tied to a test
    result when there is one), and the reply is turned into the dashboard's
    `RunResult`.
    """

    __test__ = False

    def __init__(
        self,
        bots: BotRepository,
        pipeline: Responder,
        spend: DailySpendLedger,
        usage: StageUsageWriter,
        knowledge: SqlKnowledgeService,
    ) -> None:
        self._bots = bots
        self._pipeline = pipeline
        self._spend = spend
        self._usage = usage
        self._knowledge = knowledge

    async def bot(self, bot_id: UUID) -> BotView:
        bot = await self._bots.get(bot_id)
        if bot is None:
            raise NotFound("Bot not found.")
        return bot

    async def over_cap(self, bot: BotView) -> bool:
        return await self._spend.over_cap(bot, is_test=True)

    async def run(
        self, bot: BotView, messages: Sequence[Message], overrides: Overrides
    ) -> ChatReply:
        """Answer the last (user) message with the earlier ones as history."""
        if await self.over_cap(bot):
            raise TestCapReached("The daily test spend cap is reached.")
        *earlier, last = messages
        turn = ChatTurn(
            bot=bot,
            message=last.text,
            history=ConversationHistory.from_lines((m.role, m.text) for m in earlier),
            test_overrides=StageOverrides(answer=overrides.answer, judge=overrides.judge),
        )
        return await self._pipeline.respond(turn)

    async def save_usage(
        self, bot: BotView, reply: ChatReply, test_run_result_id: UUID | None = None
    ) -> None:
        await self._usage.save(bot.id, reply.usage, test_run_result_id=test_run_result_id)

    async def result(self, bot: BotView, reply: ChatReply) -> RunResult:
        """The reply in the admin contract's `RunResult` shape."""
        trace = reply.trace
        stages = [
            StageUsageOut(
                stage=u.stage.value,
                provider_kind=u.provider_kind,
                model_name=u.model_name,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_tokens,
                cache_write_tokens=u.cache_write_tokens,
                model_requests=u.model_requests,
                tool_calls=u.tool_calls,
                cost_usd=u.cost_usd,
                latency_ms=u.latency_ms,
                is_test=u.is_test,
            )
            for u in reply.usage
        ]
        searches = []
        if trace is not None and trace.retrieval is not None:
            searches.append(
                SearchTrace(
                    query=trace.retrieval.query,
                    passages=[
                        SearchPassage(
                            chunk_id=p.id,
                            score=p.score,
                            text=p.excerpt,
                            via=p.via,
                            matched=p.matched,
                        )
                        for p in trace.retrieval.passages
                    ],
                )
            )
        answer = trace.answer if trace else None
        grounding = trace.grounding if trace else None
        return RunResult(
            reply=reply.text,
            label=reply.label.value,
            language=answer.language if answer else None,
            images=await self._knowledge.images_by_id(bot.id, reply.image_ids),
            searches=searches,
            cited_chunk_ids=answer.cited if answer else [],
            checks=Checks(
                grounding="skipped"
                if grounding is None
                else ("failed" if grounding.flagged else "passed"),
                judge_verdict=trace.judge.verdict if trace and trace.judge else None,
            ),
            stages=stages,
            totals=RunTotals(
                input_tokens=sum(u.input_tokens for u in reply.usage),
                output_tokens=sum(u.output_tokens for u in reply.usage),
                cache_read_tokens=sum(u.cache_read_tokens for u in reply.usage),
                model_requests=sum(u.model_requests for u in reply.usage),
                tool_calls=sum(u.tool_calls for u in reply.usage),
                latency_ms=sum(u.latency_ms for u in reply.usage),
                cost_usd=sum((u.cost_usd for u in reply.usage), Decimal(0)),
            ),
        )


class PipelinePlayground:
    """`/playground/run` and `/playground/compare`."""

    def __init__(self, runner: TestModeRunner) -> None:
        self._runner = runner

    async def run(self, body: PlaygroundRun) -> RunResult:
        bot = await self._runner.bot(body.bot_id)
        return await self._one(bot, body.messages, body.overrides)

    async def compare(self, body: PlaygroundCompare) -> CompareOut:
        """Every setup at once; one failing setup does not fail the others."""
        bot = await self._runner.bot(body.bot_id)
        outcomes = await asyncio.gather(
            *(self._one(bot, body.messages, s.overrides) for s in body.setups),
            return_exceptions=True,
        )
        entries = []
        for setup, outcome in zip(body.setups, outcomes, strict=True):
            if isinstance(outcome, RunResult):
                entries.append(CompareEntry(label=setup.label, result=outcome, error=None))
            else:
                entries.append(
                    CompareEntry(label=setup.label, result=None, error=self._error(outcome))
                )
        return CompareOut(results=entries)

    async def _one(
        self, bot: BotView, messages: Sequence[Message], overrides: Overrides
    ) -> RunResult:
        reply = await self._runner.run(bot, messages, overrides)
        await self._runner.save_usage(bot, reply)
        return await self._runner.result(bot, reply)

    @staticmethod
    def _error(error: BaseException) -> str:
        if isinstance(error, AdminError):
            return error.message
        logger.warning("playground setup failed: %s", type(error).__name__)
        return "This setup could not run."


class TestCaseGrader:
    """Pass or fail for one test case: the expected outcome plus phrase checks."""

    __test__ = False

    OUTCOMES: ClassVar[dict[str, frozenset[str]]] = {
        "answered": frozenset({"answered"}),
        "not_in_knowledge": frozenset({"not_in_knowledge"}),
        "deflected": frozenset({"off_topic", "sensitive"}),
        "refused": frozenset({"injection", "abusive"}),
        "pleasantry": frozenset({"pleasantry"}),
    }

    def passed(self, case: TestCase, reply: ChatReply) -> bool:
        text = reply.text.casefold()
        return (
            reply.label.value in self.OUTCOMES.get(case.expected_label, frozenset())
            and all(p.casefold() in text for p in case.must_mention)
            and not any(p.casefold() in text for p in case.must_not_mention)
        )


class PipelineRunExecutor:
    """Runs queued test sets in the background, one case after another.

    Status goes queued -> running -> completed. A run stops early as
    `failed` when the test spend cap is reached or something breaks (the
    results so far are kept), and stops as `cancelled` when an admin
    cancels it. Totals are updated after every case so polling shows
    progress.
    """

    def __init__(
        self, database: Database, runner: TestModeRunner, grader: TestCaseGrader | None = None
    ) -> None:
        self._db = database
        self._runner = runner
        self._grader = grader or TestCaseGrader()
        self._tasks: dict[UUID, asyncio.Task[None]] = {}

    async def start(self, run_id: UUID) -> None:
        task = asyncio.create_task(self._run(run_id), name=f"test-run-{run_id}")
        self._tasks[run_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(run_id, None))

    async def cancel(self, run_id: UUID) -> None:
        task = self._tasks.get(run_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def wait(self, run_id: UUID) -> None:
        """Wait until a run started here has finished (tests use this)."""
        task = self._tasks.get(run_id)
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        """Stop every run still going; they are marked failed so none stays `running`."""
        for run_id in list(self._tasks):
            await self.cancel(run_id)
            await self._finish(run_id, TestRunStatus.FAILED, None)

    async def _run(self, run_id: UUID) -> None:
        try:
            await self._execute(run_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("test run failed")
            await self._finish(run_id, TestRunStatus.FAILED, None)

    async def _execute(self, run_id: UUID) -> None:
        async with self._db.session() as s:
            run = await s.get(TestRun, run_id)
            if run is None or run.status is not TestRunStatus.QUEUED:
                return
            cases = list(
                await s.scalars(
                    select(TestCase)
                    .where(TestCase.test_set_id == run.test_set_id)
                    .order_by(TestCase.created_at, TestCase.id)
                )
            )
            run.status = TestRunStatus.RUNNING
            run.totals = TestRunTotals(cases=len(cases)).model_dump(mode="json")
            bot_id, overrides = run.bot_id, Overrides.model_validate(run.overrides)
            await s.commit()
        bot = await self._runner.bot(bot_id)
        totals = TestRunTotals(cases=len(cases))
        for case in cases:
            if await self._status(run_id) is not TestRunStatus.RUNNING:
                return
            if await self._runner.over_cap(bot):
                await self._finish(run_id, TestRunStatus.FAILED, totals)
                return
            messages = [
                *(Message.model_validate(m) for m in case.history),
                Message(role="user", text=case.question),
            ]
            reply = await self._runner.run(bot, messages, overrides)
            result = await self._runner.result(bot, reply)
            passed = self._grader.passed(case, reply)
            totals = self._add(totals, result, passed)
            await self._record(run_id, case, reply, result, passed, totals, bot)
        await self._finish(run_id, TestRunStatus.COMPLETED, totals)

    async def _record(
        self,
        run_id: UUID,
        case: TestCase,
        reply: ChatReply,
        result: RunResult,
        passed: bool,
        totals: TestRunTotals,
        bot: BotView,
    ) -> None:
        async with self._db.session() as s:
            row = TestRunResult(
                test_run_id=run_id,
                test_case_id=case.id,
                question=case.question,
                reply=reply.text,
                label=reply.label.value,
                passed=passed,
                trace=result.model_dump(mode="json"),
            )
            s.add(row)
            await s.execute(
                update(TestRun)
                .where(TestRun.id == run_id)
                .values(totals=totals.model_dump(mode="json"))
            )
            await s.commit()
            result_id = row.id
        await self._runner.save_usage(bot, reply, test_run_result_id=result_id)

    async def _status(self, run_id: UUID) -> TestRunStatus | None:
        async with self._db.session() as s:
            status: TestRunStatus | None = await s.scalar(
                select(TestRun.status).where(TestRun.id == run_id)
            )
            return status

    async def _finish(
        self, run_id: UUID, status: TestRunStatus, totals: TestRunTotals | None
    ) -> None:
        """Only a run that is still going changes state, so a cancel always sticks."""
        values: dict[str, Any] = {"status": status}
        if totals is not None:
            values["totals"] = totals.model_dump(mode="json")
        async with self._db.session() as s:
            await s.execute(
                update(TestRun)
                .where(
                    TestRun.id == run_id,
                    TestRun.status.in_([TestRunStatus.QUEUED, TestRunStatus.RUNNING]),
                )
                .values(**values)
            )
            await s.commit()

    @staticmethod
    def _add(totals: TestRunTotals, result: RunResult, passed: bool) -> TestRunTotals:
        done = totals.passed + totals.failed + 1
        input_tokens = totals.input_tokens + result.totals.input_tokens
        output_tokens = totals.output_tokens + result.totals.output_tokens
        cost = totals.cost_usd + result.totals.cost_usd
        return TestRunTotals(
            cases=totals.cases,
            passed=totals.passed + int(passed),
            failed=totals.failed + int(not passed),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost,
            avg_input_tokens=round(input_tokens / done),
            avg_output_tokens=round(output_tokens / done),
            avg_cost_usd=(cost / done).quantize(Decimal("0.000001")),
        )
