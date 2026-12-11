"""The light knowledge graph at question time: names, matching and expansion.

Ingestion (scb_worker.processing.ontology) stores pages, page links, entities,
mentions and relations per source. Here a question is matched against entity
names and aliases, and the chunks that name a matched entity, or that sit on a
page linked from a top hit with words the question uses, become extra
candidates. Only approved chunks of the same bot are ever returned, and with no
graph rows (sources not re-ingested yet) every step returns nothing.

Name handling lives here, not in the worker, so a name is normalised the same
way when it is stored and when a question is matched against it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from itertools import zip_longest
from typing import ClassVar
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import Text, any_, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from scb_core.db.enums import ItemState, RelationMethod
from scb_core.db.models import (
    KnowledgeChunk,
    KnowledgeEntity,
    KnowledgeEntityMention,
    KnowledgePage,
    KnowledgePageLink,
    KnowledgeRelation,
)
from scb_core.knowledge.passage_filters import PassageSelector
from scb_core.pipeline.models import Passage


class EntityNames:
    """Normalises names and cuts a question into candidate names.

    `normalise("Acme Security, Inc.")` is `"acme security"`: case and accents
    folded, punctuation dropped (except `&` and `+` inside a word, so `R&D`
    and `C++` survive), a trailing legal form removed.
    """

    MAX_CHARS: ClassVar[int] = 200
    _WORD: ClassVar[re.Pattern[str]] = re.compile(r"[^\W_]+(?:[&+]+[^\W_]*)*", re.UNICODE)
    # "Acme's" -> "acme"; both the ASCII and the typographic apostrophe.
    _POSSESSIVE: ClassVar[re.Pattern[str]] = re.compile(r"(?<=\w)['\u2019]s\b")
    LEGAL_FORMS: ClassVar[frozenset[str]] = frozenset(
        {"inc", "ltd", "llc", "llp", "gmbh", "plc", "corp", "corporation", "limited", "pvt"}
    )
    STOPWORDS: ClassVar[frozenset[str]] = frozenset(
        """a an and are as at be by can do does for from has have how i if in into is it its
        me my of on or our that the their them there these this those to us was we what when
        where which who why will with you your about any all also get got just more most much
        not offer offers please some tell than then need want would could should give show
        know like use using used make help include includes including explain describe
        work works""".split()
    )

    def __init__(self, max_gram_words: int = 4, max_grams: int = 80) -> None:
        self._max_words = max_gram_words
        self._max_grams = max_grams

    def words(self, text: str) -> list[str]:
        folded = unicodedata.normalize("NFKC", text).casefold()
        return self._WORD.findall(self._POSSESSIVE.sub("", folded))

    def normalise(self, name: str) -> str:
        words = self.words(name)
        while len(words) > 1 and words[-1] in self.LEGAL_FORMS:
            words.pop()
        # Cut at a word boundary, so a long name still matches its own words in a chunk.
        kept: list[str] = []
        size = -1
        for word in words:
            size += len(word) + 1
            if size > self.MAX_CHARS:
                break
            kept.append(word)
        return " ".join(kept)

    def content_words(self, text: str) -> set[str]:
        return {w for w in self.words(text) if w not in self.STOPWORDS and len(w) > 1}

    def grams(self, query: str) -> list[str]:
        """Word runs of the question that could be a name: longest first, no edge stopwords."""
        words = self.words(query)
        found: dict[str, None] = {}
        for size in range(min(self._max_words, len(words)), 0, -1):
            for start in range(len(words) - size + 1):
                run = words[start : start + size]
                if run[0] in self.STOPWORDS or run[-1] in self.STOPWORDS:
                    continue
                if size == 1 and len(run[0]) < 2:
                    continue
                found.setdefault(" ".join(run), None)
                if len(found) >= self._max_grams:
                    return list(found)
        return list(found)


class Trigrams:
    """Trigram similarity computed like Postgres' pg_trgm, so it can be tested without it."""

    _WORD: ClassVar[re.Pattern[str]] = re.compile(r"[^\W_]+", re.UNICODE)

    @classmethod
    def of(cls, text: str) -> set[str]:
        grams: set[str] = set()
        for word in cls._WORD.findall(text.casefold()):
            padded = f"  {word} "
            grams.update(padded[i : i + 3] for i in range(len(padded) - 2))
        return grams

    @classmethod
    def similarity(cls, a: str, b: str) -> float:
        ga, gb = cls.of(a), cls.of(b)
        if not ga or not gb:
            return 0.0
        return len(ga & gb) / len(ga | gb)


class PageUrls:
    """One spelling per page URL, so links found on one page meet the page they point to."""

    @staticmethod
    def key(url: str) -> str:
        try:
            parts = urlsplit(url.strip())
        except ValueError:
            return url.strip()
        path = parts.path.rstrip("/") or "/"
        netloc = parts.netloc.lower()
        return urlunsplit((parts.scheme.lower(), netloc, path, parts.query, ""))

    @staticmethod
    def host(url: str) -> str:
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            return ""
        return host.lower().removeprefix("www.")


class EntityCandidate(BaseModel):
    """An entity row as read for matching."""

    id: UUID
    name: str
    norm_name: str
    type: str
    aliases: list[str] = Field(default_factory=list)


class EntityMatch(BaseModel):
    id: UUID
    name: str
    score: float


class EntityMatcher:
    """Scores stored entities against the question's word runs.

    Exact name or alias: 1.0. Otherwise trigram similarity, only for names of
    two words or more (single words are too easy to confuse: plan, plans,
    planning), and only at or above `min_similarity`.
    """

    def __init__(
        self,
        names: EntityNames | None = None,
        min_similarity: float = 0.6,
        max_matches: int = 6,
    ) -> None:
        self._names = names or EntityNames()
        self._min = min_similarity
        self._max = max_matches

    @property
    def names(self) -> EntityNames:
        return self._names

    def fuzzy_grams(self, grams: Sequence[str]) -> list[str]:
        return [g for g in grams if " " in g]

    def match(
        self, grams: Sequence[str], candidates: Iterable[EntityCandidate]
    ) -> list[EntityMatch]:
        exact = set(grams)
        fuzzy = self.fuzzy_grams(grams)
        best: dict[UUID, EntityMatch] = {}
        for entity in candidates:
            if not self._usable(entity.norm_name):
                continue
            score = 0.0
            if entity.norm_name in exact or exact.intersection(entity.aliases):
                score = 1.0
            elif " " in entity.norm_name:
                score = max((Trigrams.similarity(entity.norm_name, g) for g in fuzzy), default=0.0)
            known = best.get(entity.id)
            if score >= self._min and (known is None or score > known.score):
                best[entity.id] = EntityMatch(id=entity.id, name=entity.name, score=score)
        ranked = sorted(best.values(), key=lambda m: (-m.score, -len(m.name), m.name))
        return ranked[: self._max]

    def _usable(self, norm_name: str) -> bool:
        return len(norm_name) >= 2 and norm_name not in self._names.STOPWORDS


class GraphSettings(BaseModel):
    """How much the graph may add to one search."""

    enabled: bool = True
    # Extra passages offered to the context step (it keeps at most `max_extra` of them).
    max_candidates: int = Field(default=12, ge=0)
    # Chunks read per matched entity.
    chunks_per_entity: int = Field(default=6, ge=1)
    # Links are followed from the pages of this many top hits.
    top_pages: int = Field(default=3, ge=0)
    max_links: int = Field(default=300, ge=0)
    # An anchor must share this share of its content words with the question.
    min_anchor_overlap: float = Field(default=0.5, gt=0, le=1)


class KnowledgeGraph:
    """Finds extra approved chunks through entities and page links."""

    def __init__(
        self,
        matcher: EntityMatcher | None = None,
        settings: GraphSettings | None = None,
    ) -> None:
        self._matcher = matcher or EntityMatcher()
        self._names = self._matcher.names
        self._settings = settings or GraphSettings()

    async def expand(
        self,
        session: AsyncSession,
        bot_id: UUID,
        query: str,
        picked: list[Passage],
        query_vector: list[float] | None,
    ) -> list[Passage]:
        """Extra passages, best first, none of them already picked."""
        settings = self._settings
        if not settings.enabled or settings.max_candidates == 0:
            return []
        exclude = {p.id for p in picked}
        by_entity = await self._entity_chunks(session, bot_id, query, exclude)
        by_link = await self._linked_chunks(session, bot_id, query, picked, exclude)
        wanted = list(dict.fromkeys([*by_entity, *by_link]))
        if not wanted:
            return []
        rows = {
            c.id: c
            for c in await session.scalars(
                select(KnowledgeChunk).where(
                    KnowledgeChunk.id.in_(wanted),
                    KnowledgeChunk.bot_id == bot_id,
                    KnowledgeChunk.state == ItemState.APPROVED,
                )
            )
        }
        # Alternate entity and link finds, so neither kind crowds the other out.
        queues = [
            [(cid, via, found) for cid in self._ranked(found, rows, query_vector)]
            for via, found in (("entity", by_entity), ("link", by_link))
        ]
        extras: list[Passage] = []
        for pair in zip_longest(*queues):
            for item in pair:
                if item is not None and item[0] not in exclude:
                    cid, via, found = item
                    exclude.add(cid)
                    extras.append(self._passage(rows[cid], via, found[cid]))
        return extras[: settings.max_candidates]

    def _ranked(
        self,
        found: dict[UUID, list[str]],
        rows: dict[UUID, KnowledgeChunk],
        query_vector: list[float] | None,
    ) -> list[UUID]:
        """Chunks naming more matched things first, then the closest to the question."""

        def order(cid: UUID) -> tuple[int, float, int]:
            closeness = PassageSelector.cosine(query_vector, self._vector(rows[cid]))
            return (-len(found[cid]), -closeness, rows[cid].ordinal)

        return sorted((cid for cid in found if cid in rows), key=order)

    # Entities

    async def _entity_chunks(
        self, session: AsyncSession, bot_id: UUID, query: str, exclude: set[UUID]
    ) -> dict[UUID, list[str]]:
        """Approved chunks that name (or carry a fact about) a matched entity."""
        grams = self._names.grams(query)
        if not grams:
            return {}
        fuzzy = self._matcher.fuzzy_grams(grams)
        condition = or_(
            KnowledgeEntity.norm_name.in_(grams),
            KnowledgeEntity.aliases.overlap(literal(grams, ARRAY(Text))),
            *(
                [KnowledgeEntity.norm_name.op("%")(any_(literal(fuzzy, ARRAY(Text))))]
                if fuzzy
                else []
            ),
        )
        rows = await session.execute(
            select(
                KnowledgeEntity.id,
                KnowledgeEntity.name,
                KnowledgeEntity.norm_name,
                KnowledgeEntity.type,
                KnowledgeEntity.aliases,
            )
            .where(KnowledgeEntity.bot_id == bot_id, condition)
            .limit(200)
        )
        matches = self._matcher.match(
            grams,
            [
                EntityCandidate(
                    id=r.id, name=r.name, norm_name=r.norm_name, type=r.type, aliases=r.aliases
                )
                for r in rows
            ],
        )
        if not matches:
            return {}
        names = {m.id: m.name for m in matches}
        limit = self._settings.chunks_per_entity * len(matches)
        approved = (KnowledgeChunk.bot_id == bot_id, KnowledgeChunk.state == ItemState.APPROVED)
        mentions = await session.execute(
            select(KnowledgeEntityMention.chunk_id, KnowledgeEntityMention.entity_id)
            .join(KnowledgeChunk, KnowledgeChunk.id == KnowledgeEntityMention.chunk_id)
            .where(
                KnowledgeEntityMention.bot_id == bot_id,
                KnowledgeEntityMention.entity_id.in_(list(names)),
                *approved,
            )
            .order_by(KnowledgeEntityMention.count.desc(), KnowledgeChunk.ordinal)
            .limit(limit)
        )
        # Stated facts about a matched entity, either way round: "Detection part_of
        # Managed security" brings the Detection section to a question about managed security.
        facts = await session.execute(
            select(
                KnowledgeRelation.chunk_id,
                KnowledgeRelation.subject_id,
                KnowledgeRelation.object_id,
            )
            .join(KnowledgeChunk, KnowledgeChunk.id == KnowledgeRelation.chunk_id)
            .where(
                KnowledgeRelation.bot_id == bot_id,
                or_(
                    KnowledgeRelation.subject_id.in_(list(names)),
                    KnowledgeRelation.object_id.in_(list(names)),
                ),
                KnowledgeRelation.method != RelationMethod.COOCCURRENCE,
                *approved,
            )
            .order_by(KnowledgeRelation.weight.desc(), KnowledgeChunk.ordinal)
            .limit(limit)
        )
        pairs: list[tuple[UUID, UUID]] = [(r.chunk_id, r.entity_id) for r in mentions]
        for r in facts:
            pairs += [(r.chunk_id, e) for e in (r.subject_id, r.object_id) if e in names]
        found: dict[UUID, list[str]] = {}
        for chunk_id, entity_id in pairs:
            if chunk_id is None or chunk_id in exclude:
                continue
            named = found.setdefault(chunk_id, [])
            if names[entity_id] not in named:
                named.append(names[entity_id])
        return found

    # Links

    async def _linked_chunks(
        self,
        session: AsyncSession,
        bot_id: UUID,
        query: str,
        picked: list[Passage],
        exclude: set[UUID],
    ) -> dict[UUID, list[str]]:
        """Approved chunks on pages that a top hit's page links to with the question's words."""
        settings = self._settings
        urls = list(
            dict.fromkeys(
                str(p.location["url"])
                for p in picked[: settings.top_pages]
                if p.location.get("url")
            )
        )
        if not urls or settings.max_links == 0:
            return {}
        links = await session.execute(
            select(KnowledgePageLink.target_key, KnowledgePageLink.anchor_text)
            .join(KnowledgePage, KnowledgePage.id == KnowledgePageLink.page_id)
            .where(
                KnowledgePage.bot_id == bot_id,
                KnowledgePageLink.bot_id == bot_id,
                KnowledgePage.url.in_(urls),
            )
            .limit(settings.max_links)
        )
        anchors = AnchorFilter(self._names, settings.min_anchor_overlap).relevant(
            query, [(r.target_key, r.anchor_text) for r in links]
        )
        if not anchors:
            return {}
        pages = await session.execute(
            select(KnowledgePage.url, KnowledgePage.url_key).where(
                KnowledgePage.bot_id == bot_id, KnowledgePage.url_key.in_(list(anchors))
            )
        )
        target_urls = {r.url: anchors[r.url_key] for r in pages if r.url not in urls}
        if not target_urls:
            return {}
        chunks = await session.execute(
            select(KnowledgeChunk.id, KnowledgeChunk.location)
            .where(
                KnowledgeChunk.bot_id == bot_id,
                KnowledgeChunk.state == ItemState.APPROVED,
                KnowledgeChunk.location["url"].astext.in_(list(target_urls)),
            )
            .order_by(KnowledgeChunk.ordinal)
            .limit(settings.chunks_per_entity * len(target_urls))
        )
        return {
            r.id: [target_urls[str(r.location.get("url"))]]
            for r in chunks
            if r.id not in exclude and str(r.location.get("url")) in target_urls
        }

    # Helpers

    @staticmethod
    def _vector(chunk: KnowledgeChunk) -> list[float] | None:
        return None if chunk.embedding is None else [float(x) for x in chunk.embedding]

    def _passage(self, chunk: KnowledgeChunk, via: str, matched: list[str]) -> Passage:
        return Passage.model_validate(
            {
                "id": chunk.id,
                "text": chunk.text,
                "headings": list(chunk.headings or []),
                "location": dict(chunk.location or {}),
                "embedding": self._vector(chunk),
                "via": via,
                "matched": matched[:5],
            }
        )


class AnchorFilter:
    """Keeps links whose anchor words are mostly words of the question.

    "Read more" and menu labels unrelated to the question fall out; an anchor
    "Managed detection" survives for "what does managed detection include?".
    """

    def __init__(self, names: EntityNames, min_overlap: float = 0.5) -> None:
        self._names = names
        self._min = min_overlap

    def relevant(self, query: str, links: Iterable[tuple[str, str]]) -> dict[str, str]:
        """Target key -> the best anchor text, for the links worth following."""
        asked = self._names.content_words(query)
        best: dict[str, tuple[float, str]] = {}
        for target, anchor in links:
            words = self._names.content_words(anchor)
            if not words or not asked:
                continue
            overlap = len(words & asked) / len(words)
            if overlap >= self._min and overlap > best.get(target, (0.0, ""))[0]:
                best[target] = (overlap, anchor.strip())
        return {target: anchor for target, (_, anchor) in best.items()}
