"""Pure steps that turn fused search hits into a clean, varied set of passages.

No database and no model here, so each step is easy to test. The retriever
runs them in order: drop link lists, rerank (optional), pick with MMR, then
widen each pick to its section or neighbours and add knowledge-graph extras.
The picks themselves are always sent; only what is added around them is held to
a character budget.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from scb_core.pipeline.models import Passage


class Reranker(Protocol):
    """Reorders candidates by relevance to the query (e.g. a CPU cross-encoder)."""

    async def rerank(self, query: str, passages: list[Passage]) -> list[Passage]: ...


class NoOpReranker:
    """Default: keeps the fused order."""

    async def rerank(self, query: str, passages: list[Passage]) -> list[Passage]:
        return passages


class LowValueFilter:
    """Spots chunks that are mostly navigation: menus, footers, link lists.

    Crawled pages repeat these blocks and they match almost any question
    about the product, so they crowd out real content.
    """

    _LINK = re.compile(r"!?\[[^\]]*\]\([^)]*\)")
    _BARE_URL = re.compile(r"https?://\S+")
    _MARKERS = re.compile(r"[\s\-*+•>|#:,;/\\]+")

    def __init__(self, max_link_share: float = 0.6, min_text_chars: int = 40) -> None:
        self._max_link_share = max_link_share
        self._min_text_chars = min_text_chars

    def is_low_value(self, text: str) -> bool:
        stripped = text.strip()
        if not stripped:
            return True
        links = self._LINK.findall(stripped)
        if not links:
            return False
        link_chars = sum(len(m) for m in links)
        if link_chars / len(stripped) > self._max_link_share:
            return True
        # A list where most lines are only links is a menu even if the lines are long.
        lines = [line for line in stripped.splitlines() if line.strip()]
        link_only = sum(1 for line in lines if not self.prose(line))
        if len(lines) >= 3 and link_only / len(lines) > self._max_link_share:
            return True
        return len(self.prose(stripped)) < self._min_text_chars

    def prose(self, text: str) -> str:
        """The text with links, bare URLs and list markers removed."""
        without = self._BARE_URL.sub(" ", self._LINK.sub(" ", text))
        return self._MARKERS.sub(" ", without).strip()

    def keep(self, passages: list[Passage]) -> list[Passage]:
        return [p for p in passages if not self.is_low_value(p.text)]


class PassageSelector:
    """Picks `k` passages: no near-copies, then MMR so they cover different ground.

    A near-copy has the same words as a passage already kept (or a subset of
    them, as an overlapping chunk does) and an embedding at least
    `duplicate_similarity` alike. Similar embeddings alone are not enough: "Plan A
    costs $10" and "Plan B costs $20" embed almost the same but say different things.

    MMR (maximal marginal relevance) scores each candidate as
    `lambda * relevance - (1 - lambda) * similarity to what is already chosen`.
    Relevance is the fused score relative to the best one.
    """

    _SPACES = re.compile(r"\s+")
    _WORDS = re.compile(r"\w+")

    def __init__(self, mmr_lambda: float = 0.7, duplicate_similarity: float = 0.95) -> None:
        self._lambda = mmr_lambda
        self._duplicate = duplicate_similarity

    @classmethod
    def normalise(cls, text: str) -> str:
        return cls._SPACES.sub(" ", text).strip().casefold()

    @staticmethod
    def cosine(a: list[float] | None, b: list[float] | None) -> float:
        if not a or not b or len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
        return dot / norm if norm else 0.0

    def select(self, candidates: list[Passage], k: int) -> list[Passage]:
        """`candidates` come best first; the result keeps the pick order."""
        unique = self._without_duplicates(candidates)
        if k < 1 or not unique:
            return []
        top = max((p.score for p in unique), default=0.0) or 1.0
        remaining = list(unique)
        chosen: list[Passage] = [remaining.pop(0)]
        while remaining and len(chosen) < k:
            best_index, best_value = 0, -math.inf
            for index, candidate in enumerate(remaining):
                redundancy = max(self.cosine(candidate.embedding, c.embedding) for c in chosen)
                value = self._lambda * (candidate.score / top) - (1 - self._lambda) * redundancy
                if value > best_value:
                    best_index, best_value = index, value
            chosen.append(remaining.pop(best_index))
        return chosen

    @classmethod
    def words(cls, text: str) -> frozenset[str]:
        return frozenset(cls._WORDS.findall(text.casefold()))

    def _without_duplicates(self, candidates: list[Passage]) -> list[Passage]:
        kept: list[tuple[Passage, frozenset[str]]] = []
        seen: set[str] = set()
        for passage in candidates:
            key = self.normalise(passage.text)
            if key in seen:
                continue
            words = self.words(passage.text)
            if any(self._near_copy(passage, words, k, kw) for k, kw in kept):
                continue
            seen.add(key)
            kept.append((passage, words))
        return [p for p, _ in kept]

    def _near_copy(
        self, passage: Passage, words: frozenset[str], other: Passage, other_words: frozenset[str]
    ) -> bool:
        if not (words <= other_words or other_words <= words):
            return False
        return self.cosine(passage.embedding, other.embedding) > self._duplicate


class SectionJoiner:
    """Joins the approved chunks of one heading section into one text, in reading order.

    Chunks of one section repeat the end of the chunk before them (the chunker's
    overlap), so that repeat is cut where it is found. A section longer than
    `max_chars` is not used at all: half a section would read as the whole of it.
    """

    def __init__(self, max_chars: int = 4_000, min_overlap_chars: int = 20) -> None:
        self._max = max_chars
        self._min_overlap = max(1, min_overlap_chars)

    @property
    def max_chars(self) -> int:
        return self._max

    def join(self, texts: Sequence[str]) -> str | None:
        out = ""
        for raw in texts:
            text = raw.strip()
            if out and text:
                text = text[self._overlap(out, text) :].lstrip()
            if not text:
                continue
            out = f"{out}\n{text}" if out else text
            if len(out) > self._max:
                return None
        return out or None

    def _overlap(self, before: str, text: str) -> int:
        """Length of the longest start of `text` that `before` ends with."""
        for size in range(min(len(before), len(text)), self._min_overlap - 1, -1):
            if before.endswith(text[:size]):
                return size
        return 0


class NeighbourContext:
    """Widens each passage with its section or neighbours and adds graph extras, in a budget.

    The passages themselves always stay and cost nothing here: `budget_chars` is
    only for what is added around them (sections, neighbours, graph extras), so a
    long list of large hits cannot use it all up before any context is added.

    For each passage, best first, its whole heading section is used when one is
    known and fits (`via` becomes "section"); otherwise the neighbour before, then
    after, each skipped whole when it no longer fits. A section already shown for
    another passage is not sent twice, and neighbours that sit inside a shown
    section are skipped.

    The `priority` best passages go first, each up to a fair share of what is left
    (the rest of the budget split between the top passages still to come and one
    share kept back for everything after them). Graph extras (passages found
    through entities or links) come next, so a long tail of search hits cannot
    starve them, then the remaining passages, each up to an even share of what is
    left. At most `max_extra` extras are kept; menus, copies, passages inside a
    shown section and near-duplicates of a passage (embedding cosine) are dropped
    first. Extras are sent as they are, never widened.
    """

    def __init__(
        self,
        budget_chars: int = 10_000,
        low_value: LowValueFilter | None = None,
        max_extra: int = 4,
        priority: int = 3,
        duplicate_similarity: float = 0.95,
    ) -> None:
        self._budget = max(0, budget_chars)
        self._low_value = low_value or LowValueFilter()
        self._max_extra = max_extra
        self._priority = max(0, priority)
        self._duplicate = duplicate_similarity

    def attach(
        self,
        passages: list[Passage],
        before: Mapping[UUID, str],
        after: Mapping[UUID, str],
        sections: Mapping[UUID, str] | None = None,
        extras: list[Passage] | None = None,
    ) -> list[Passage]:
        """`before`, `after` and `sections` map a passage id to text; extras go last."""
        state = _Budget(self._budget, passages)
        sections = sections or {}
        extras = extras or []
        updates: dict[UUID, dict[str, object]] = {}
        top, rest = passages[: self._priority], passages[self._priority :]
        later = 1 if extras or rest else 0
        for index, passage in enumerate(top):
            share = state.left // (len(top) - index + later)
            self._widen(passage, before, after, sections, state, updates, share)
        added = self._extras(extras, passages, state)
        for index, passage in enumerate(rest):
            share = state.left // (len(rest) - index)
            self._widen(passage, before, after, sections, state, updates, share)
        widened = [p.model_copy(update=updates[p.id]) if p.id in updates else p for p in passages]
        return widened + added

    def _widen(
        self,
        passage: Passage,
        before: Mapping[UUID, str],
        after: Mapping[UUID, str],
        sections: Mapping[UUID, str],
        state: _Budget,
        updates: dict[UUID, dict[str, object]],
        share: int,
    ) -> None:
        """Adds at most `share` characters of context to one passage."""
        section = sections.get(passage.id, "").strip()
        key = PassageSelector.normalise(section)
        if section and key != PassageSelector.normalise(passage.text):
            if key in state.sections:
                return  # another passage already shows this whole section
            # The section replaces the passage text, so only the difference is new cost.
            cost = max(0, len(section) - len(passage.text))
            if cost <= share and state.fits(cost):
                state.spend(cost)
                state.sections.add(key)
                updates[passage.id] = {"section": section, "via": "section"}
                return
        spent = 0
        for field, source in (("context_before", before), ("context_after", after)):
            text = source.get(passage.id, "").strip()
            key = PassageSelector.normalise(text)
            if not text or state.seen(key) or self._low_value.is_low_value(text):
                continue
            if spent + len(text) > share or not state.fits(len(text)):
                continue
            spent += len(text)
            state.spend(len(text))
            state.texts.add(key)
            updates.setdefault(passage.id, {})[field] = text

    def _extras(
        self, extras: list[Passage], passages: list[Passage], state: _Budget
    ) -> list[Passage]:
        kept: list[Passage] = []
        for extra in extras:
            if len(kept) >= self._max_extra:
                break
            key = PassageSelector.normalise(extra.text)
            if not key or state.seen(key) or self._low_value.is_low_value(extra.text):
                continue
            if any(
                PassageSelector.cosine(extra.embedding, p.embedding) > self._duplicate
                for p in [*passages, *kept]
            ):
                continue
            if not state.fits(len(extra.text)):
                continue
            state.spend(len(extra.text))
            state.texts.add(key)
            # Only the chunk itself: an extra never brings a section or neighbours along.
            kept.append(
                extra.model_copy(update={"section": "", "context_before": "", "context_after": ""})
            )
        return kept


class _Budget:
    """Characters added so far, and the normalised texts already shown."""

    def __init__(self, budget: int, passages: list[Passage]) -> None:
        self.budget = budget
        self.used = 0
        self.texts = {PassageSelector.normalise(p.text) for p in passages}
        self.sections: set[str] = set()

    @property
    def left(self) -> int:
        return max(0, self.budget - self.used)

    def fits(self, size: int) -> bool:
        return self.used + size <= self.budget

    def spend(self, size: int) -> None:
        self.used += size

    def seen(self, key: str) -> bool:
        """Already shown, on its own or inside a shown section."""
        return key in self.texts or any(key in section for section in self.sections)
