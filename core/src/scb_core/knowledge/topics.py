"""The bot's knowledge topic summary: built from approved chunks, no model call.

The worker refreshes it after ingestion and the admin API after review
decisions, both through `TopicSummaryStore`.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from typing import ClassVar, Protocol

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from scb_core.db import Database
from scb_core.db.enums import ItemState
from scb_core.db.models import BotTopicSummary, KnowledgeChunk

logger = logging.getLogger(__name__)


class KnowledgeChangeListener(Protocol):
    """Told when a bot's approved knowledge changed (the answer cache's generations)."""

    async def knowledge_changed(self, bot_id: uuid.UUID) -> None: ...


class TopicSummarizer:
    """Builds a short "what this bot knows about" text from headings and frequent terms."""

    MAX_CHARS: ClassVar[int] = 1500
    MAX_HEADINGS: ClassVar[int] = 25
    MAX_TERMS: ClassVar[int] = 20
    STOPWORDS: ClassVar[frozenset[str]] = frozenset(
        """about above after again all also and any are because been before being between both
        but can could did does doing down during each few for from further had has have having her
        here hers him his how into its just more most not now off once only other our out over own
        same she should some such than that the their them then there these they this those through
        too under until very was were what when where which while who whom why will with would you
        your yours""".split()
    )
    _WORD = re.compile(r"[A-Za-z][A-Za-z\-']{2,29}")

    def build(self, headings: Iterable[list[str]], texts: Iterable[str]) -> str:
        """Top-level headings in order of first appearance, then the most frequent terms."""
        topics = self._topics(headings)
        terms = self._terms(texts, taken={t.lower() for t in topics})
        parts = []
        if topics:
            parts.append("Topics: " + "; ".join(topics) + ".")
        if terms:
            parts.append("Key terms: " + ", ".join(terms) + ".")
        return self._fit(" ".join(parts))

    def _topics(self, headings: Iterable[list[str]]) -> list[str]:
        seen: dict[str, None] = {}
        for path in headings:
            if path:
                title = " ".join(path[0].split())[:80]
                if title:
                    seen.setdefault(title, None)
            if len(seen) >= self.MAX_HEADINGS:
                break
        return list(seen)

    def _terms(self, texts: Iterable[str], taken: set[str]) -> list[str]:
        counts: Counter[str] = Counter()
        for text in texts:
            counts.update(
                word.lower()
                for word in self._WORD.findall(text)
                if word.lower() not in self.STOPWORDS
            )
        ranked = (word for word, _ in counts.most_common() if word not in taken)
        return [word for _, word in zip(range(self.MAX_TERMS), ranked, strict=False)]

    def _fit(self, summary: str) -> str:
        if len(summary) <= self.MAX_CHARS:
            return summary
        return summary[: self.MAX_CHARS - 1].rsplit(" ", 1)[0] + "…"


class TopicSummaryStore:
    """Rebuilds and saves a bot's topic summary from its approved chunks.

    Every refresh means the approved knowledge changed, so the listener (the
    answer cache) is told too; a listener failure is logged, never raised.
    """

    MAX_CHUNKS: ClassVar[int] = 5000

    def __init__(
        self,
        database: Database,
        summarizer: TopicSummarizer | None = None,
        listener: KnowledgeChangeListener | None = None,
    ) -> None:
        self._database = database
        self._summarizer = summarizer or TopicSummarizer()
        self._listener = listener

    async def refresh(self, bot_id: uuid.UUID) -> str:
        async with self._database.session() as session:
            rows = (
                await session.execute(
                    select(KnowledgeChunk.headings, KnowledgeChunk.text)
                    .where(
                        KnowledgeChunk.bot_id == bot_id,
                        KnowledgeChunk.state == ItemState.APPROVED,
                    )
                    .order_by(KnowledgeChunk.source_id, KnowledgeChunk.ordinal)
                    .limit(self.MAX_CHUNKS)
                )
            ).all()
            summary = self._summarizer.build((r[0] for r in rows), (r[1] for r in rows))
            statement = insert(BotTopicSummary).values(bot_id=bot_id, summary=summary)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[BotTopicSummary.bot_id],
                    set_={"summary": summary, "updated_at": func.now()},
                )
            )
            await session.commit()
        if self._listener is not None:
            try:
                await self._listener.knowledge_changed(bot_id)
            except Exception as exc:
                logger.warning("knowledge change listener failed: %s", type(exc).__name__)
        return summary
