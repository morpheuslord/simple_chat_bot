"""NeighbourContext with sections and knowledge-graph extras: dedupe, order and budget."""

from __future__ import annotations

from uuid import UUID

from scb_core.knowledge.passage_filters import NeighbourContext, SectionJoiner
from scb_core.pipeline.models import Passage

PROSE = "Our analysts watch every alert around the clock and call you when it matters. "


def passage(n: int, text: str, **extra: object) -> Passage:
    return Passage.model_validate({"id": UUID(int=n), "text": text, **extra})


def test_section_replaces_neighbours_and_marks_the_passage() -> None:
    hit = passage(1, "Detection runs all day.")
    section = "Managed security\nDetection runs all day.\nResponse isolates hosts fast."
    [out] = NeighbourContext().attach(
        [hit], {hit.id: "before text that is long enough"}, {}, {hit.id: section}
    )
    assert out.section == section and out.via == "section"
    assert out.context_before == "" and out.context_after == ""
    assert out.full_text == section


def test_a_section_is_sent_once_even_for_two_hits_inside_it() -> None:
    a = passage(1, "Detection runs all day.")
    b = passage(2, "Response isolates hosts fast.")
    section = "Detection runs all day.\nResponse isolates hosts fast."
    out = NeighbourContext().attach([a, b], {}, {}, {a.id: section, b.id: section})
    assert [p.section for p in out] == [section, ""]
    assert [p.via for p in out] == ["section", "search"]


def test_section_that_does_not_fit_falls_back_to_neighbours() -> None:
    hit = passage(1, "Short hit text.")
    out = NeighbourContext(budget_chars=60).attach(
        [hit], {hit.id: "Neighbour sentence before."}, {}, {hit.id: "x " * 200}
    )
    assert out[0].section == "" and out[0].via == "search"
    assert out[0].context_before == "Neighbour sentence before."


def test_neighbour_inside_a_shown_section_is_not_repeated() -> None:
    a = passage(1, "Alpha hit sentence.")
    b = passage(2, "Bravo hit sentence.")
    section = "Alpha hit sentence. Shared neighbour paragraph with real words in it."
    out = NeighbourContext().attach(
        [a, b],
        {b.id: "Shared neighbour paragraph with real words in it."},
        {},
        {a.id: section},
    )
    assert out[0].section == section
    assert out[1].context_before == ""


def test_extras_are_added_after_the_passages_and_marked() -> None:
    hit = passage(1, PROSE)
    extra = passage(
        9,
        "Pricing starts at 99 dollars a month for small teams.",
        via="entity",
        matched=["Pricing"],
    )
    out = NeighbourContext().attach([hit], {}, {}, {}, [extra])
    assert [p.id for p in out] == [hit.id, extra.id]
    assert out[1].via == "entity" and out[1].matched == ["Pricing"]


def test_extras_are_filtered_capped_and_budgeted() -> None:
    hit = passage(1, PROSE, embedding=[1.0, 0.0])
    section = PROSE + "The whole detection section explains escalation paths in detail."
    extras = [
        passage(10, PROSE, via="entity"),  # same text as a hit
        passage(11, "- [Home](/)\n- [About](/a)\n- [Blog](/b)", via="link"),  # menu
        passage(
            12, "The whole detection section explains escalation paths in detail.", via="entity"
        ),  # inside the shown section
        passage(13, "A near copy by meaning.", embedding=[0.99, 0.01], via="entity"),
        *[
            passage(20 + i, f"Distinct extra number {i} about onboarding steps.", via="link")
            for i in range(6)
        ],
    ]
    out = NeighbourContext(max_extra=4).attach([hit], {}, {}, {hit.id: section}, extras)
    added = out[1:]
    assert [p.id.int for p in added] == [20, 21, 22, 23]
    assert all(p.via == "link" for p in added)


def test_extras_never_break_the_budget_but_hits_always_stay() -> None:
    hits = [passage(i, "y" * 100) for i in range(3)]
    extra = passage(9, "z " * 100, via="entity")
    out = NeighbourContext(budget_chars=150).attach(hits, {}, {}, {}, [extra])
    assert [p.id.int for p in out] == [0, 1, 2]


def test_hits_cost_nothing_so_large_hits_do_not_starve_context() -> None:
    hits = [passage(i, "y" * 5000) for i in range(3)]
    extra = passage(9, "Extra passage found through the graph, real prose.", via="link")
    out = NeighbourContext(budget_chars=len(extra.text)).attach(hits, {}, {}, {}, [extra])
    assert out[-1].id == extra.id


def test_top_passages_get_context_before_extras_and_the_rest_after() -> None:
    hits = [passage(i, f"Hit number {i} with enough words to be real.") for i in range(5)]
    neighbours = {h.id: f"Neighbour of hit {h.id.int}, also real prose here." for h in hits}
    extra = passage(9, "Extra passage found through the graph, real prose.", via="link")
    size = len(neighbours[hits[0].id])
    # Each top hit may take a fair share: what is left over the top hits still to come
    # plus one share kept for everything after them. That leaves room for the extra.
    budget = 4 * size + len(extra.text) - 1  # one short of a fourth neighbour
    out = NeighbourContext(budget_chars=budget, priority=3).attach(
        hits, neighbours, {}, {}, [extra]
    )
    assert [bool(p.context_before) for p in out[:5]] == [True, True, True, False, False]
    assert out[-1].id == extra.id


def test_one_top_hit_cannot_take_the_whole_budget() -> None:
    hits = [passage(i, f"Hit number {i} with enough words to be real.") for i in range(3)]
    huge = {hits[0].id: "Huge section text. " * 200}
    neighbours = {h.id: f"Neighbour of hit {h.id.int}, also real prose here." for h in hits}
    out = NeighbourContext(budget_chars=3000, priority=3).attach(hits, neighbours, {}, huge)
    assert out[0].section == "" and out[0].context_before  # too big for its share
    assert all(p.context_before for p in out)


REALISTIC = (
    "Managed detection covers every endpoint, server and cloud account you run, and our "
    "analysts triage alerts around the clock so your team only hears about real threats. "
)


def realistic(n: int, chars: int = 1800) -> str:
    text = f"Passage {n}. " + REALISTIC * (chars // len(REALISTIC) + 1)
    return text[:chars]


def test_sections_and_extras_attach_with_ten_realistic_passages() -> None:
    hits = [
        passage(i, realistic(i), embedding=[1.0 if j == i else 0.0 for j in range(30)])
        for i in range(10)
    ]
    sections = {
        h.id: f"Heading {h.id.int}\n{h.text}\n" + realistic(100 + h.id.int, 1200) for h in hits
    }
    neighbours = {h.id: realistic(200 + h.id.int, 1800) for h in hits}
    extras = [
        passage(
            50 + i,
            realistic(50 + i),
            via="entity",
            embedding=[1.0 if j == 20 + i else 0.0 for j in range(30)],
        )
        for i in range(3)
    ]
    out = NeighbourContext().attach(hits, neighbours, {}, sections, extras)
    assert [p.via for p in out[:3]] == ["section"] * 3  # the top hits get their sections
    assert [p.id.int for p in out[10:]] == [50, 51, 52]  # and graph extras are actually sent
    assert all(p.text == h.text for p, h in zip(out, hits, strict=False))
    added = sum(
        len(p.section) - len(p.text) if p.section else len(p.context_before) + len(p.context_after)
        for p in out[:10]
    ) + sum(len(p.text) for p in out[10:])
    assert added <= 10_000


def test_extras_never_carry_a_section_or_neighbours() -> None:
    hit = passage(1, PROSE)
    extra = passage(
        9,
        "Pricing starts at 99 dollars a month for small teams.",
        via="entity",
        section="Held sibling text that must never be sent.",
        context_before="Held neighbour text.",
    )
    [_, added] = NeighbourContext().attach([hit], {}, {}, {}, [extra])
    assert added.section == "" and added.context_before == ""
    assert added.full_text == extra.text


def test_section_joiner_keeps_order_and_cuts_the_chunk_overlap() -> None:
    first = "Alpha opens the section. Bravo carries on with the second sentence."
    second = "Bravo carries on with the second sentence. Charlie ends it here."
    assert SectionJoiner().join([first, second]) == (
        "Alpha opens the section. Bravo carries on with the second sentence.\nCharlie ends it here."
    )


def test_section_joiner_does_not_cut_tiny_accidental_overlaps() -> None:
    assert SectionJoiner().join(["Ends with a.", "a. starts the next"]) == (
        "Ends with a.\na. starts the next"
    )


def test_section_joiner_drops_sections_over_the_limit_and_empty_ones() -> None:
    joiner = SectionJoiner(max_chars=50)
    assert joiner.join(["x" * 30, "y" * 30]) is None
    assert joiner.join([]) is None
    assert joiner.join(["  ", ""]) is None
    assert joiner.join(["  short  "]) == "short"


def test_no_sections_and_no_extras_keeps_the_old_behaviour() -> None:
    hit = passage(1, "Plain hit text that is long enough.")
    assert NeighbourContext().attach([hit], {}, {}) == [hit]
    assert NeighbourContext().attach([], {}, {}, {}, []) == []
