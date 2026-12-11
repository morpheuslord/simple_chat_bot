"""Knowledge graph logic without a database: names, trigrams, URLs, matching, expansion."""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Any
from uuid import UUID

import pytest
from scb_core.db.models import KnowledgeChunk
from scb_core.knowledge.graph import (
    AnchorFilter,
    EntityCandidate,
    EntityMatcher,
    EntityNames,
    GraphSettings,
    KnowledgeGraph,
    PageUrls,
    Trigrams,
)
from scb_core.pipeline.models import Passage

NAMES = EntityNames()


def candidate(
    n: int, name: str, aliases: list[str] | None = None, type_: str = "term"
) -> EntityCandidate:
    return EntityCandidate(
        id=UUID(int=n),
        name=name,
        norm_name=NAMES.normalise(name),
        type=type_,
        aliases=[NAMES.normalise(a) for a in aliases or []],
    )


# ---------------------------------------------------------------- names


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Acme Security, Inc.", "acme security"),
        ("ACME   security LTD", "acme security"),
        ("Acme's Managed Security", "acme managed security"),
        ("Acme’s SOC", "acme soc"),
        ("R&D and C++", "r&d and c++"),
        ("Café Déjà Vu", "café déjà vu"),
        ("Inc", "inc"),  # a legal form alone is still a name
        ("  ", ""),
        ("!!! ??? ---", ""),
    ],
)
def test_normalise(raw: str, expected: str) -> None:
    assert NAMES.normalise(raw) == expected


def test_normalise_cuts_long_names_at_a_word_boundary() -> None:
    name = " ".join(["word"] * 100)
    norm = NAMES.normalise(name)
    assert len(norm) <= EntityNames.MAX_CHARS
    assert norm.split() == ["word"] * len(norm.split())


def test_grams_are_longest_first_without_edge_stopwords() -> None:
    grams = NAMES.grams("What does Managed Security include?")
    assert grams[0] == "managed security"
    assert "managed" in grams and "security" in grams
    assert not any(g.split()[0] in EntityNames.STOPWORDS for g in grams)
    assert not any(g.split()[-1] in EntityNames.STOPWORDS for g in grams)


def test_grams_are_capped_and_safe_on_hostile_input() -> None:
    assert NAMES.grams("") == []
    assert NAMES.grams("the of and to") == []
    huge = " ".join(f"w{i}" for i in range(5000))
    assert len(EntityNames(max_grams=80).grams(huge)) == 80
    assert NAMES.grams("'; DROP TABLE knowledge_entities; --") == [
        "drop table knowledge entities",
        "drop table knowledge",
        "table knowledge entities",
        "drop table",
        "table knowledge",
        "knowledge entities",
        "drop",
        "table",
        "knowledge",
        "entities",
    ]


# ---------------------------------------------------------------- trigrams


def test_trigram_similarity_matches_pg_trgm() -> None:
    # pg_trgm: similarity('word', 'two words') = 0.36363637
    assert Trigrams.similarity("word", "two words") == pytest.approx(0.3636, abs=1e-3)
    assert Trigrams.similarity("managed security", "managed security") == 1.0
    assert Trigrams.similarity("", "anything") == 0.0
    assert Trigrams.similarity("!!!", "???") == 0.0


# ---------------------------------------------------------------- urls


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://Acme.Test/Services/", "https://acme.test/Services"),
        ("https://acme.test/services#top", "https://acme.test/services"),
        ("https://acme.test", "https://acme.test/"),
        ("https://acme.test/?a=1", "https://acme.test/?a=1"),
        ("HTTPS://acme.test/x/", "https://acme.test/x"),
    ],
)
def test_page_url_key(url: str, key: str) -> None:
    assert PageUrls.key(url) == key


def test_page_url_host_ignores_www_and_bad_urls() -> None:
    assert PageUrls.host("https://www.Acme.test/a") == "acme.test"
    assert PageUrls.host("http://[::1") == ""
    assert PageUrls.key("http://[::1") == "http://[::1"


# ---------------------------------------------------------------- matching


def test_exact_name_and_alias_score_one() -> None:
    matcher = EntityMatcher()
    grams = NAMES.grams("Is MSSP the same as managed security?")
    found = matcher.match(
        grams,
        [
            candidate(1, "Managed Security"),
            candidate(2, "Managed Security Service Provider", aliases=["MSSP"]),
            candidate(3, "Pricing"),
        ],
    )
    assert {m.id.int: m.score for m in found} == {1: 1.0, 2: 1.0}


def test_fuzzy_match_needs_two_words_and_the_threshold() -> None:
    matcher = EntityMatcher(min_similarity=0.6)
    found = matcher.match(
        NAMES.grams("tell me about managed securty services"),
        [candidate(1, "Managed Security Services"), candidate(2, "Plans")],
    )
    assert [m.id.int for m in found] == [1]
    assert 0.6 <= found[0].score < 1.0
    # One-word names are never matched fuzzily: "plan" is not "plans".
    assert matcher.match(NAMES.grams("which plan?"), [candidate(2, "Plans")]) == []


def test_stopword_and_tiny_names_never_match() -> None:
    found = EntityMatcher().match(
        NAMES.grams("what is it"), [candidate(1, "It"), candidate(2, "A")]
    )
    assert found == []


def test_matches_are_ranked_and_capped() -> None:
    matcher = EntityMatcher(max_matches=2)
    grams = NAMES.grams("managed security detection response")
    found = matcher.match(
        grams,
        [
            candidate(1, "Detection"),
            candidate(2, "Managed Security"),
            candidate(3, "Response"),
        ],
    )
    assert len(found) == 2
    # Equal scores: the longer, more specific name first.
    assert found[0].id.int == 2


# ---------------------------------------------------------------- anchors


def test_anchor_filter_keeps_links_named_like_the_question() -> None:
    anchors = AnchorFilter(NAMES, 0.5).relevant(
        "What does managed detection include?",
        [
            ("https://acme.test/mdr", "Managed detection"),
            ("https://acme.test/mdr", "MDR"),
            ("https://acme.test/blog", "Read more"),
            ("https://acme.test/careers", "Careers at Acme"),
            ("https://acme.test/empty", ""),
        ],
    )
    assert anchors == {"https://acme.test/mdr": "Managed detection"}


def test_anchor_filter_with_an_empty_question() -> None:
    assert AnchorFilter(NAMES).relevant("", [("x", "Managed detection")]) == {}


# ---------------------------------------------------------------- expansion (no database)


class ScriptedSession:
    """Answers the graph's queries in order, from canned rows."""

    def __init__(self, results: list[list[Any]], chunks: list[KnowledgeChunk]) -> None:
        self._results = results
        self._chunks = chunks
        self.statements: list[str] = []

    async def execute(self, statement: Any) -> list[Any]:
        self.statements.append(str(statement))
        return self._results.pop(0) if self._results else []

    async def scalars(self, statement: Any) -> list[KnowledgeChunk]:
        self.statements.append(str(statement))
        return self._chunks


def chunk_row(n: int, text: str, url: str = "", ordinal: int = 0) -> KnowledgeChunk:
    return KnowledgeChunk(
        id=UUID(int=n),
        text=text,
        headings=[],
        location={"url": url} if url else {},
        ordinal=ordinal,
        embedding=None,
    )


async def test_expand_interleaves_entity_and_link_finds_and_skips_picks() -> None:
    entity = UUID(int=500)
    picked = Passage(id=UUID(int=1), text="hit", location={"url": "https://a.test/"})
    session = ScriptedSession(
        [
            # entity candidates
            [NS(id=entity, name="Acme Shield", norm_name="acme shield", type="term", aliases=[])],
            # mentions (the pick itself is skipped)
            [
                NS(chunk_id=UUID(int=1), entity_id=entity),
                NS(chunk_id=UUID(int=2), entity_id=entity),
                NS(chunk_id=UUID(int=3), entity_id=entity),
            ],
            # stated facts
            [NS(chunk_id=UUID(int=3), subject_id=UUID(int=9), object_id=entity)],
            # links from the top page
            [NS(target_key="https://a.test/shield", anchor_text="Acme Shield details")],
            # pages behind them
            [NS(url="https://a.test/shield", url_key="https://a.test/shield")],
            # their chunks
            [NS(id=UUID(int=4), location={"url": "https://a.test/shield"})],
        ],
        [
            chunk_row(2, "Two.", ordinal=2),
            chunk_row(3, "Three.", ordinal=3),
            chunk_row(4, "Four.", "https://a.test/shield"),
        ],
    )
    extras = await KnowledgeGraph().expand(
        session,  # type: ignore[arg-type]
        UUID(int=7),
        "what is acme shield?",
        [picked],
        None,
    )
    assert [(p.id.int, p.via) for p in extras] == [(2, "entity"), (4, "link"), (3, "entity")]
    assert extras[1].matched == ["Acme Shield details"]
    assert all(p.rank_vector is None and p.score == 0.0 for p in extras)


async def test_expand_does_nothing_when_off_or_nothing_matches() -> None:
    off = KnowledgeGraph(settings=GraphSettings(enabled=False))
    session = ScriptedSession([], [])
    assert await off.expand(session, UUID(int=7), "anything", [], None) == []  # type: ignore[arg-type]
    assert session.statements == []
    # Only stopwords: no entity query is even sent, and no pages to follow.
    assert await KnowledgeGraph().expand(session, UUID(int=7), "what is it", [], None) == []  # type: ignore[arg-type]
    assert session.statements == []
