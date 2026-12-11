"""Data shapes that flow through the answer pipeline."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, Field
from pydantic_ai.messages import ModelMessage

from scb_core.abuse.events import ScoringEvent
from scb_core.bots import BotView, ModelRef
from scb_core.llm.usage import StageUsageRecord


class ReplyLabel(StrEnum):
    PLEASANTRY = "pleasantry"
    ANSWERED = "answered"
    NOT_IN_KNOWLEDGE = "not_in_knowledge"
    OFF_TOPIC = "off_topic"
    SENSITIVE = "sensitive"
    INJECTION = "injection"
    ABUSIVE = "abusive"
    UNAVAILABLE = "unavailable"


# The labels the answer model may choose ("unavailable" is ours alone).
ModelLabel = Literal[
    "pleasantry", "answered", "not_in_knowledge", "off_topic", "sensitive", "injection", "abusive"
]


# ---------------------------------------------------------------- retrieval


# Why a passage is in the list: found by search, found by search and widened to its
# heading section, or added by the knowledge graph (a named entity, or a page linked
# from a top hit).
PassageVia = Literal["search", "section", "entity", "link"]


class Passage(BaseModel):
    """One approved knowledge chunk found for a question.

    `rank_vector` and `rank_text` are its places (from 1) in the similarity
    and full-text lists before they were fused; None when it was not in one.
    Passages added by the knowledge graph have neither, and `matched` says
    which entity names or link words brought them in.
    """

    id: UUID
    text: str
    headings: list[str] = Field(default_factory=list)
    location: dict[str, Any] = Field(default_factory=dict)
    score: float = 0.0
    rank_vector: int | None = None
    rank_text: int | None = None
    image_ids: list[UUID] = Field(default_factory=list)
    embedding: list[float] | None = Field(default=None, exclude=True, repr=False)
    # Text of the chunks just before and after this one in the same source, so the
    # answer model sees the whole section. Empty when none fit the budget.
    context_before: str = ""
    context_after: str = ""
    # The whole heading section the chunk sits in (the chunk included), shown instead of
    # the neighbours when it fits the budget.
    section: str = ""
    via: PassageVia = "search"
    matched: list[str] = Field(default_factory=list)

    @property
    def full_text(self) -> str:
        """The chunk with its section or its neighbours, in reading order."""
        if self.section:
            return self.section
        return "\n\n".join(t for t in (self.context_before, self.text, self.context_after) if t)


class RetrievalResult(BaseModel):
    """`query_embedding` is the question's vector (None when embedding failed);
    the answer cache reuses it, so a near-duplicate check costs no extra embedding."""

    passages: list[Passage] = Field(default_factory=list)
    embed_model: str = ""
    latency_ms: int = 0
    query_embedding: list[float] | None = Field(default=None, exclude=True, repr=False)


class Retriever(Protocol):
    """Finds approved passages for a bot (no model call besides embedding)."""

    async def retrieve(self, bot_id: UUID, query: str, k: int = 10) -> RetrievalResult: ...

    async def topic_summary(self, bot_id: UUID) -> str: ...


class SpendLedger(Protocol):
    """Daily spend per bot (visitor traffic) and for test runs."""

    async def over_cap(self, bot: BotView, is_test: bool) -> bool: ...

    async def add(self, bot: BotView, cost_usd: Decimal, is_test: bool) -> None: ...


# ---------------------------------------------------------------- model output


class Reply(BaseModel):
    """What the answer model returns, labelled and answered in one call."""

    label: ModelLabel = Field(description="Exactly one label for the visitor message.")
    language: str = Field(
        default="en", max_length=16, description="ISO 639-1 code of the visitor's language."
    )
    answer: str = Field(
        default="",
        max_length=6000,
        description="The answer for 'answered'; leave empty for every other label.",
    )
    cited_passage_ids: list[str] = Field(
        default_factory=list,
        max_length=12,
        description="IDs like 'P1' of every passage the answer uses.",
    )
    image_ids: list[str] = Field(
        default_factory=list,
        max_length=12,
        description="IDs like 'I1' of images linked to cited passages worth showing.",
    )


class Judgement(BaseModel):
    """What the judge model returns."""

    verdict: Literal["ok", "unsupported", "sensitive"] = Field(
        description="ok: every sentence is supported and safe; unsupported: some sentence "
        "is not backed by the passages; sensitive: something must not be shared."
    )
    problem_sentences: list[int] = Field(
        default_factory=list, max_length=100, description="Numbers of the problem sentences."
    )


# ---------------------------------------------------------------- pipeline I/O


class StageOverrides(BaseModel):
    """Playground model choices that replace the bot's saved ones for one run."""

    answer: ModelRef | None = None
    judge: ModelRef | None = None


class ChatTurn(BaseModel):
    """One visitor message to answer.

    `test_overrides` set (even empty) means test mode: usage is test spend
    and the reply carries a full trace.
    """

    bot: BotView
    session_id: str | None = None
    message: str
    history: list[ModelMessage] = Field(default_factory=list)
    test_overrides: StageOverrides | None = None

    @property
    def is_test(self) -> bool:
        return self.test_overrides is not None


class GuardTrace(BaseModel):
    verdict: str
    rules: list[str] = Field(default_factory=list)
    normalized_chars: int = 0


class PassageTrace(BaseModel):
    alias: str
    id: UUID
    score: float
    headings: list[str]
    excerpt: str
    image_ids: list[UUID]
    via: PassageVia = "search"
    matched: list[str] = Field(default_factory=list)


class RetrievalTrace(BaseModel):
    query: str
    passages: list[PassageTrace] = Field(default_factory=list)
    embed_model: str = ""


class AnswerTrace(BaseModel):
    model: str
    label: str | None = None
    language: str | None = None
    answer: str | None = None
    cited: list[UUID] = Field(default_factory=list)
    image_ids: list[UUID] = Field(default_factory=list)
    failure: str | None = None


class SentenceCheck(BaseModel):
    index: int
    text: str
    skipped: bool = False
    similarity: float = 0.0
    overlap: float = 0.0
    missing_facts: list[str] = Field(default_factory=list)
    supported: bool = True
    # True when `text` holds the labels of a diagram block rather than a sentence.
    diagram: bool = False


class GroundingReport(BaseModel):
    """Result of the cheap, model-free check of an answered reply."""

    sentences: list[SentenceCheck] = Field(default_factory=list)
    sensitivity_reasons: list[str] = Field(default_factory=list)
    non_english: bool = False
    embedding_failed: bool = False

    @property
    def unsupported(self) -> list[int]:
        return [s.index for s in self.sentences if not s.supported]

    @property
    def flagged(self) -> bool:
        return bool(
            self.unsupported
            or self.sensitivity_reasons
            or self.non_english
            or self.embedding_failed
        )


class JudgeTrace(BaseModel):
    model: str
    verdict: str | None = None
    problem_sentences: list[int] = Field(default_factory=list)
    failure: str | None = None


class PipelineTrace(BaseModel):
    """Everything the playground shows about one run (test mode only)."""

    guard: GuardTrace
    retrieval: RetrievalTrace | None = None
    answer: AnswerTrace | None = None
    grounding: GroundingReport | None = None
    judge: JudgeTrace | None = None
    final_label: ReplyLabel
    notes: list[str] = Field(default_factory=list)


class CacheMatch(StrEnum):
    EXACT = "exact"
    SEMANTIC = "semantic"


class CacheHit(BaseModel):
    """How a reply came from the answer cache instead of a model call."""

    match: CacheMatch
    similarity: float = Field(ge=-1.0, le=1.0)


class ChatReply(BaseModel):
    text: str
    label: ReplyLabel
    image_ids: list[UUID] = Field(default_factory=list)
    events: list[ScoringEvent] = Field(default_factory=list)
    usage: list[StageUsageRecord] = Field(default_factory=list)
    trace: PipelineTrace | None = None
    cache: CacheHit | None = None


class Responder(Protocol):
    async def respond(self, turn: ChatTurn) -> ChatReply: ...
