"""Pure steps of retrieval: link-list filter, dedupe + MMR, neighbour budget. No database."""

from __future__ import annotations

from uuid import UUID

import pytest
from scb_core.knowledge.passage_filters import (
    LowValueFilter,
    NeighbourContext,
    NoOpReranker,
    PassageSelector,
)
from scb_core.pipeline.models import Passage

NAV = (
    "- [Managed security (MSSP)](../mssp.html) - [Cybersecurity](../services/cyber.html) "
    "- [Cloud](../cloud.html) - [Contact](../contact.html)"
)
PROSE = "Managed services mean we run and monitor your IT estate for a fixed monthly fee."


def passage(n: int, text: str, score: float = 0.03, vector: list[float] | None = None) -> Passage:
    return Passage(id=UUID(int=n), text=text, score=score, embedding=vector)


# ---------------------------------------------------------------- low value


@pytest.mark.parametrize(
    "text",
    [
        NAV,
        "",
        "   \n ",
        "- [A](a.html)\n- [B](b.html)\n- [C](c.html)\n- [D](d.html)",
        "[Home](/) | [About](/about) | [Contact](/contact)",
        "![logo](logo.png)",
        "See [pricing](/p) now",  # links plus under 40 chars of other text
    ],
)
def test_navigation_chunks_are_low_value(text: str) -> None:
    assert LowValueFilter().is_low_value(text)


@pytest.mark.parametrize(
    "text",
    [
        PROSE,
        "Short fact.",  # short but no links: a real fact is kept
        f"{PROSE} Read more in the [pricing guide](https://acme.example/pricing).",
        "- Monitoring runs around the clock\n- Patching happens monthly\n- Backups are tested",
        "x" * 500,
    ],
)
def test_real_content_is_kept(text: str) -> None:
    assert not LowValueFilter().is_low_value(text)


def test_keep_drops_only_the_nav_passages() -> None:
    kept = LowValueFilter().keep([passage(1, NAV), passage(2, PROSE), passage(3, NAV)])
    assert [p.id.int for p in kept] == [2]


def test_hostile_link_markup_does_not_crash() -> None:
    nasty = "[" * 5000 + "](" * 5000 + "x" * 1000
    LowValueFilter().is_low_value(nasty)


# ---------------------------------------------------------------- dedupe + MMR


def test_identical_text_is_dropped_whatever_the_spacing_or_case() -> None:
    picked = PassageSelector().select(
        [
            passage(1, "Same block of text."),
            passage(2, "  same   BLOCK of\ntext. "),
            passage(3, "x"),
        ],
        5,
    )
    assert [p.id.int for p in picked] == [1, 3]


def test_near_duplicate_embeddings_are_dropped() -> None:
    a, b, c = [1.0, 0.0, 0.0], [0.999, 0.01, 0.0], [0.0, 1.0, 0.0]
    picked = PassageSelector().select(
        [
            passage(1, "Backups run nightly to two regions.", vector=a),
            passage(2, "Backups run nightly.", vector=b),  # an overlapping piece of 1
            passage(3, "three", vector=c),
        ],
        5,
    )
    assert [p.id.int for p in picked] == [1, 3]


def test_similar_embeddings_with_different_words_are_kept() -> None:
    a, b = [1.0, 0.0], [0.999, 0.01]
    picked = PassageSelector().select(
        [
            passage(1, "Plan A costs $10 a month.", vector=a),
            passage(2, "Plan B costs $20 a month.", vector=b),
        ],
        5,
    )
    assert [p.id.int for p in picked] == [1, 2]


def test_mmr_prefers_a_different_passage_over_a_similar_one() -> None:
    top = [1.0, 0.0]
    similar = [0.9, 0.436]  # cosine to top about 0.9, under the duplicate limit
    other = [0.0, 1.0]
    candidates = [
        passage(1, "a", score=1.0, vector=top),
        passage(2, "b", score=0.9, vector=similar),
        passage(3, "c", score=0.8, vector=other),
    ]
    assert [p.id.int for p in PassageSelector().select(candidates, 2)] == [1, 3]
    # With no diversity pressure the plain ranking wins.
    plain = PassageSelector(mmr_lambda=1.0).select(candidates, 2)
    assert [p.id.int for p in plain] == [1, 2]


def test_select_respects_k_and_edge_inputs() -> None:
    many = [passage(i, f"text {i}", score=1 / i) for i in range(1, 8)]
    assert len(PassageSelector().select(many, 3)) == 3
    assert PassageSelector().select(many, 0) == []
    assert PassageSelector().select([], 3) == []
    assert len(PassageSelector().select(many, 99)) == 7


def test_missing_embeddings_do_not_break_selection() -> None:
    assert PassageSelector.cosine(None, [1.0]) == 0.0
    assert PassageSelector.cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert PassageSelector.cosine([1.0], [1.0, 0.0]) == 0.0


async def test_noop_reranker_keeps_order() -> None:
    items = [passage(2, "b"), passage(1, "a")]
    assert await NoOpReranker().rerank("q", items) == items


# ---------------------------------------------------------------- neighbours


def test_neighbours_are_attached_in_reading_order() -> None:
    p = passage(1, "Middle section text that is long enough to matter.")
    out = NeighbourContext().attach(
        [p], {p.id: "Intro to the section, setting the scene."}, {p.id: "What follows next."}
    )
    assert out[0].context_before.startswith("Intro")
    assert out[0].full_text.index("Intro") < out[0].full_text.index("Middle")
    assert out[0].full_text.index("Middle") < out[0].full_text.index("What follows")
    assert out[0].text == p.text  # the chunk itself is untouched


def test_neighbours_stop_at_the_budget_but_passages_stay() -> None:
    a, b, c = passage(1, "a" * 100), passage(2, "b" * 100), passage(3, "c" * 100)
    before = {a.id: "x" * 80, b.id: "y" * 80, c.id: "z" * 80}
    # The budget is for added context only; the passages themselves always go.
    out = NeighbourContext(budget_chars=250).attach([a, b, c], before, {})
    assert [len(p.context_before) for p in out] == [80, 80, 80]
    out = NeighbourContext(budget_chars=200).attach([a, b, c], before, {})
    assert sum(len(p.context_before) + len(p.context_after) for p in out) <= 200
    assert [p.text for p in out] == [a.text, b.text, c.text]


def test_zero_budget_adds_nothing() -> None:
    p = passage(1, "text")
    assert NeighbourContext(budget_chars=0).attach([p], {p.id: "before"}, {p.id: "after"}) == [p]


def test_nav_and_repeated_neighbours_are_skipped() -> None:
    a, b = passage(1, "First chunk of prose."), passage(2, "Second chunk of prose.")
    out = NeighbourContext().attach(
        [a, b],
        {a.id: NAV, b.id: "First chunk of prose."},  # nav menu; and a copy of a selected chunk
        {a.id: "Second chunk of prose."},  # is itself selected
    )
    assert all(not p.context_before and not p.context_after for p in out)
