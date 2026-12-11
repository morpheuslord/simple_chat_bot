"""The answer pipeline (spec section 8): guard, retrieve, one call, check, route."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

from scb_core.bots import BotView, ModelRef
from scb_core.db.enums import UsageStage
from scb_core.llm.factory import BuiltModel, ModelCallLimits, ModelFactory, ModelUnavailable
from scb_core.llm.prices import PriceTable
from scb_core.llm.usage import StageUsageRecord, UsageRecorder
from scb_core.pipeline.agents import CallBudget, CallFailure
from scb_core.pipeline.cache import AnswerCache, CachedAnswer, CacheLookup
from scb_core.pipeline.grounding import GroundingCheck
from scb_core.pipeline.guard import GuardVerdict, InputGuard
from scb_core.pipeline.history import ConversationHistory
from scb_core.pipeline.judge import JudgeAgent, JudgeContext
from scb_core.pipeline.models import (
    AnswerTrace,
    CacheHit,
    ChatReply,
    ChatTurn,
    GroundingReport,
    GuardTrace,
    JudgeTrace,
    PassageTrace,
    PipelineTrace,
    ReplyLabel,
    RetrievalResult,
    RetrievalTrace,
    Retriever,
    SpendLedger,
)
from scb_core.pipeline.reply import AnswerContext, AnswerOutcome, ReplyAgent
from scb_core.pipeline.router import ReplyRouter, RoutedReply

logger = logging.getLogger(__name__)


class PipelineSettings(BaseModel):
    """Install-wide knobs for the pipeline (per-bot limits live in BotLimits)."""

    model_config = ConfigDict(frozen=True)

    top_k: int = Field(default=10, ge=1, le=20)
    answer_budget: CallBudget = CallBudget()
    judge_budget: CallBudget = CallBudget()
    judge_max_output_tokens: int = Field(default=200, ge=16, le=4000)
    chars_per_token: int = Field(default=4, ge=1, le=10)
    require_single_pass: bool = True


@dataclass
class _Run:
    """What one `respond` call has gathered so far."""

    turn: ChatTurn
    text: str = ""
    usage: list[StageUsageRecord] = field(default_factory=list)
    guard: GuardTrace | None = None
    retrieval: RetrievalTrace | None = None
    answer: AnswerTrace | None = None
    grounding: GroundingReport | None = None
    judge: JudgeTrace | None = None
    notes: list[str] = field(default_factory=list)
    cache: CacheLookup | None = None
    cache_hit: CacheHit | None = None
    query_vector: list[float] | None = None

    @property
    def bot(self) -> BotView:
        return self.turn.bot

    @property
    def is_test(self) -> bool:
        return self.turn.is_test


class AnswerPipeline:
    """Answers one visitor message.

    Single pass: the guard runs first with no model, then retrieval (local
    embedding only), then exactly one answer call. An `answered` reply goes
    through the cheap grounding check, and only a flagged one costs a second
    call to the judge. Every other label sends the bot's configured message.
    Nothing here raises for provider trouble: it becomes the unavailable reply.

    With an answer cache, a session's first message is looked up after every
    gate and before the answer call: an exact match before retrieval, a
    near-duplicate right after it (reusing retrieval's question vector). A hit
    skips the model calls; a grounded answer the judge never had to see is
    stored for next time.
    """

    def __init__(
        self,
        guard: InputGuard,
        retriever: Retriever,
        factory: ModelFactory,
        reply_agent: ReplyAgent,
        judge: JudgeAgent,
        grounding: GroundingCheck,
        router: ReplyRouter,
        recorder: UsageRecorder,
        spend: SpendLedger | None = None,
        settings: PipelineSettings | None = None,
        prices: PriceTable | None = None,
        cache: AnswerCache | None = None,
    ) -> None:
        self._guard = guard
        self._retriever = retriever
        self._factory = factory
        self._reply_agent = reply_agent
        self._judge = judge
        self._grounding = grounding
        self._router = router
        self._recorder = recorder
        self._spend = spend
        self._settings = settings or PipelineSettings()
        self._prices = prices
        self._cache = cache

    async def respond(self, turn: ChatTurn) -> ChatReply:
        run = _Run(turn=turn)
        guard = self._guard.inspect(turn.message, turn.bot)
        run.text = guard.text
        run.guard = GuardTrace(
            verdict=guard.verdict, rules=guard.rules, normalized_chars=len(guard.text)
        )
        if guard.verdict is not GuardVerdict.PASS:
            run.usage.append(self._recorder.no_model(UsageStage.ANSWER, run.is_test))
            return self._finish(run, self._router.for_guard(guard, turn.bot))
        return self._finish(run, await self._answer(run))

    # ------------------------------------------------------------ stages

    async def _answer(self, run: _Run) -> RoutedReply:
        bot = run.bot
        if self._spend is not None and await self._spend.over_cap(bot, run.is_test):
            return self._unavailable(run, "daily spend cap reached")
        refs = self._model_refs(run)
        if refs is None:
            return self._unavailable(run, "no answer model configured")
        run.cache = await self._open_cache(run)
        if run.cache is not None and (hit := await run.cache.exact()) is not None:
            return self._from_cache(run, hit)
        if self._prices is not None:
            self._recorder.update_prices(await self._prices.book())
        answer_ref, fallback_ref, _ = refs
        limits = ModelCallLimits(
            max_output_tokens=bot.config.limits.max_output_tokens,
            timeout_s=bot.config.limits.answer_timeout_s,
        )
        try:
            built = await self._factory.build(
                answer_ref, limits, fallback_ref, self._settings.require_single_pass
            )
        except ModelUnavailable:
            return self._unavailable(run, "answer model unavailable")

        try:
            ctx = await self._context(run, limits)
        except Exception as exc:  # database or embedding trouble
            logger.warning("retrieval failed: %s", type(exc).__name__)
            return self._unavailable(run, "retrieval failed")
        if run.cache is not None:
            hit = await run.cache.similar(run.query_vector, self._embed_model(run))
            if hit is not None:
                return self._from_cache(run, hit)

        outcome = await self._reply_agent.answer(
            built, ctx, run.text, limits, self._settings.answer_budget, run.is_test
        )
        await self._record(run, outcome.usage)
        run.answer = self._answer_trace(built, outcome)

        if outcome.reply is None:
            if outcome.failure is CallFailure.INVALID_OUTPUT:
                return self._router.canned(ReplyLabel.NOT_IN_KNOWLEDGE, bot, visitor_caused=False)
            return self._unavailable(run, f"answer call failed: {outcome.failure}")

        label = ReplyLabel(outcome.reply.label)
        if label is not ReplyLabel.ANSWERED:
            # The model's own text is dropped; the configured message is sent.
            return self._router.canned(label, bot, pleasantry=self._guard.pleasantry_kind(run.text))
        routed = await self._check(run, outcome, limits)
        if run.cache is not None and self._cacheable(run, routed):
            await run.cache.store(routed, run.query_vector, self._embed_model(run))
        return routed

    async def _check(
        self, run: _Run, outcome: AnswerOutcome, limits: ModelCallLimits
    ) -> RoutedReply:
        assert outcome.reply is not None
        bot = run.bot
        report = await self._grounding.check(
            outcome.reply.answer, outcome.reply.language, outcome.cited, bot
        )
        run.grounding = report
        if not report.flagged:
            return self._router.answered(outcome.reply.answer, outcome.image_ids)

        conservative = self._router.canned(
            ReplyLabel.SENSITIVE if report.sensitivity_reasons else ReplyLabel.NOT_IN_KNOWLEDGE,
            bot,
            visitor_caused=False,
        )
        refs = self._model_refs(run)
        assert refs is not None
        judge_limits = ModelCallLimits(
            max_output_tokens=self._settings.judge_max_output_tokens, timeout_s=limits.timeout_s
        )
        try:
            judge_model = await self._factory.build(
                refs[2], judge_limits, None, self._settings.require_single_pass
            )
        except ModelUnavailable:
            run.notes.append("judge model unavailable")
            return conservative

        ctx = JudgeContext(
            bot=bot,
            sentences=[s.text for s in report.sentences],
            diagram_sentences=[s.index for s in report.sentences if s.diagram],
            passages=outcome.cited,
            flags=self._flags(report),
        )
        verdict = await self._judge.review(
            judge_model, ctx, judge_limits, self._settings.judge_budget, run.is_test
        )
        await self._record(run, verdict.usage)
        judgement = verdict.judgement
        run.judge = JudgeTrace(
            model=judge_model.primary.model_name,
            verdict=judgement.verdict if judgement else None,
            problem_sentences=judgement.problem_sentences if judgement else [],
            failure=verdict.failure,
        )
        if judgement is None:
            return conservative
        if judgement.verdict == "ok":
            return self._router.answered(outcome.reply.answer, outcome.image_ids)
        if judgement.verdict == "sensitive":
            return self._router.canned(ReplyLabel.SENSITIVE, bot, visitor_caused=False)
        problems = set(judgement.problem_sentences)
        kept = [s for s in report.sentences if s.index not in problems]
        if not any(not s.skipped for s in kept):
            return self._router.canned(ReplyLabel.NOT_IN_KNOWLEDGE, bot, visitor_caused=False)
        run.notes.append(f"dropped {len(problems)} unsupported sentence(s)")
        kept_text = self._grounding.without(outcome.reply.answer, problems)
        return self._router.answered(kept_text, outcome.image_ids)

    # ------------------------------------------------------------ cache

    async def _open_cache(self, run: _Run) -> CacheLookup | None:
        """Only real visitors' first messages use the cache: a follow-up
        depends on the conversation, and the playground tests the models."""
        if self._cache is None or run.is_test or run.turn.history:
            return None
        return await self._cache.open(run.bot, run.text)

    def _from_cache(self, run: _Run, cached: CachedAnswer) -> RoutedReply:
        run.cache_hit = cached.hit
        run.notes.append(f"answered from the cache ({cached.hit.match.value} match)")
        run.usage.append(self._recorder.no_model(UsageStage.ANSWER, run.is_test))
        return cached.reply

    @staticmethod
    def _cacheable(run: _Run, routed: RoutedReply) -> bool:
        """An answer the grounding check passed on its own; anything the judge
        had to look at, or trimmed, is never reused."""
        return (
            routed.label is ReplyLabel.ANSWERED
            and run.grounding is not None
            and not run.grounding.flagged
            and run.judge is None
        )

    @staticmethod
    def _embed_model(run: _Run) -> str:
        return run.retrieval.embed_model if run.retrieval is not None else ""

    # ------------------------------------------------------------ helpers

    def _model_refs(self, run: _Run) -> tuple[ModelRef, ModelRef | None, ModelRef] | None:
        """(answer, fallback, judge) for this run, with playground overrides applied."""
        overrides = run.turn.test_overrides
        saved = run.bot.config.models
        answer = (overrides.answer if overrides else None) or (saved.answer if saved else None)
        if answer is None:
            return None
        judge = (overrides.judge if overrides else None) or (saved.judge if saved else None)
        overridden = overrides is not None and overrides.answer is not None
        fallback = None if overridden or saved is None else saved.fallback
        return answer, fallback, judge or answer

    async def _context(self, run: _Run, limits: ModelCallLimits) -> AnswerContext:
        bot = run.bot
        turns = bot.config.limits.history_turns
        transcript = ConversationHistory.transcript(run.turn.history, turns)
        previous = next((t for role, t in reversed(transcript) if role == "visitor"), "")
        query = f"{previous}\n{run.text}" if previous else run.text
        retrieval = await self._retriever.retrieve(bot.id, query, self._settings.top_k)
        run.query_vector = retrieval.query_embedding
        run.usage.append(
            self._recorder.local(
                UsageStage.EMBED_QUERY, retrieval.embed_model, retrieval.latency_ms, run.is_test
            )
        )
        summary = await self._retriever.topic_summary(bot.id)
        ctx = AnswerContext.build(
            bot,
            summary,
            retrieval.passages,
            transcript,
            limits.max_output_tokens * self._settings.chars_per_token,
        )
        run.retrieval = self._retrieval_trace(query, retrieval, ctx)
        return ctx

    async def _record(self, run: _Run, usage: StageUsageRecord) -> None:
        run.usage.append(usage)
        if self._spend is not None and usage.cost_usd > 0:
            await self._spend.add(run.bot, usage.cost_usd, run.is_test)

    def _unavailable(self, run: _Run, note: str) -> RoutedReply:
        run.notes.append(note)
        if not any(u.stage is UsageStage.ANSWER for u in run.usage):
            run.usage.append(self._recorder.no_model(UsageStage.ANSWER, run.is_test))
        return self._router.canned(ReplyLabel.UNAVAILABLE, run.bot)

    def _finish(self, run: _Run, routed: RoutedReply) -> ChatReply:
        trace = None
        if run.is_test:
            assert run.guard is not None
            trace = PipelineTrace(
                guard=run.guard,
                retrieval=run.retrieval,
                answer=run.answer,
                grounding=run.grounding,
                judge=run.judge,
                final_label=routed.label,
                notes=run.notes,
            )
        return ChatReply(
            text=routed.text,
            label=routed.label,
            image_ids=routed.image_ids if routed.label is ReplyLabel.ANSWERED else [],
            events=routed.events,
            usage=run.usage,
            trace=trace,
            cache=run.cache_hit,
        )

    @staticmethod
    def _flags(report: GroundingReport) -> list[str]:
        flags = [
            f"sentence {s.index}: not matched to its passages"
            + (f"; facts not found: {', '.join(s.missing_facts)}" if s.missing_facts else "")
            for s in report.sentences
            if not s.supported
        ]
        flags += [f"sensitivity: {reason}" for reason in report.sensitivity_reasons]
        if report.non_english:
            flags.append("answer is not in English; compare meaning, not wording")
        if report.embedding_failed:
            flags.append("similarity check unavailable")
        return flags

    @staticmethod
    def _answer_trace(built: BuiltModel, outcome: AnswerOutcome) -> AnswerTrace:
        reply = outcome.reply
        return AnswerTrace(
            model=f"{built.primary.provider_kind}:{built.primary.model_name}",
            label=reply.label if reply else None,
            language=reply.language if reply else None,
            answer=reply.answer if reply else None,
            cited=[p.id for p in outcome.cited],
            image_ids=outcome.image_ids,
            failure=outcome.failure,
        )

    @staticmethod
    def _retrieval_trace(
        query: str, retrieval: RetrievalResult, ctx: AnswerContext
    ) -> RetrievalTrace:
        return RetrievalTrace(
            query=query,
            embed_model=retrieval.embed_model,
            passages=[
                PassageTrace(
                    alias=alias,
                    id=p.id,
                    score=p.score,
                    headings=p.headings,
                    excerpt=p.text[:300],
                    image_ids=p.image_ids,
                    via=p.via,
                    matched=p.matched,
                )
                for alias, p in ctx.passages.items()
            ],
        )
