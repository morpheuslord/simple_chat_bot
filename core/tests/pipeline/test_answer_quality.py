"""Answer brief wording and grounding with Markdown, lists and neighbour context."""

from __future__ import annotations

from uuid import UUID

import pytest
from scb_core.pipeline.grounding import GroundingCheck, SentenceSplitter
from scb_core.pipeline.models import Passage
from scb_core.pipeline.reply import AnswerBrief, AnswerContext
from scb_core.screening import SensitivityScanner

from .conftest import hash_embedder, make_bot

SECTION = Passage(
    id=UUID(int=1),
    text="Managed services mean a provider runs and monitors your IT systems for you.",
    headings=["Managed services"],
    context_after="The provider also patches servers every month and tests backups weekly.",
)


def _check() -> GroundingCheck:
    return GroundingCheck(hash_embedder(), SensitivityScanner())


# ---------------------------------------------------------------- brief


def test_brief_allows_light_markdown_and_multi_passage_answers() -> None:
    ctx = AnswerContext.build(make_bot(), "", [SECTION], [], 3000)
    text = AnswerBrief().instructions(ctx)
    assert "plain text" not in text
    assert "under 3000 characters" in text
    for needle in ("**bold**", "*italic*", "`inline code`", "[label](https://...)", "No headings"):
        assert needle in text, needle
    assert "combine what several passages say" in text
    assert "Stay grounded" in text
    # Grounding and label rules are untouched.
    assert "Answer ONLY from the knowledge passages" in text
    assert "not_in_knowledge" in text


def test_brief_still_points_to_the_diagram_rule_only_when_enabled() -> None:
    on = AnswerBrief().instructions(AnswerContext.build(make_bot(), "", [], [], 1600))
    off = AnswerBrief().instructions(
        AnswerContext.build(make_bot(diagrams=False), "", [], [], 1600)
    )
    assert "rule 8" in on
    assert "diagram" not in off.lower()


def test_prompt_carries_neighbour_context_only_when_present() -> None:
    plain = Passage(id=UUID(int=2), text="Plain passage.")
    ctx = AnswerContext.build(make_bot(), "", [SECTION, plain], [], 1600)
    prompt = AnswerBrief().prompt(ctx, "what is it?")
    assert prompt.count("context_after") == 1
    assert "context_before" not in prompt


# ---------------------------------------------------------------- splitter


def test_numbered_list_marker_is_not_split_off() -> None:
    sentences = SentenceSplitter().split("1. Monitoring runs all day.\n2. Patching is monthly.")
    assert sentences == ["Monitoring runs all day.", "Patching is monthly."]


def test_markdown_is_reduced_to_its_words() -> None:
    sentences = SentenceSplitter().split(
        "**Managed** services use `agents`. See [pricing](https://acme.example/p)."
    )
    assert sentences[0] == "Managed services use agents."
    assert sentences[1] == "See pricing https://acme.example/p."


def test_dropping_a_bullet_keeps_the_other_bullets_on_their_lines() -> None:
    splitter = SentenceSplitter()
    parts = splitter.parts("Intro line.\n- first point\n- second point")
    assert splitter.join([parts[0], parts[2]]) == "Intro line.\n- second point"


# ---------------------------------------------------------------- grounding


async def test_numbered_and_bold_answer_is_not_flagged_for_its_digits() -> None:
    answer = (
        "**Managed services** mean a provider runs and monitors your IT systems.\n"
        "1. The provider runs and monitors your IT systems.\n"
        "2. The provider also patches servers every month."
    )
    report = await _check().check(answer, "en", [SECTION], make_bot())
    assert not report.flagged, report.unsupported
    assert all(not s.missing_facts for s in report.sentences)


async def test_sentence_from_neighbour_context_is_grounded() -> None:
    answer = "The provider also patches servers every month and tests backups weekly."
    without = SECTION.model_copy(update={"context_after": ""})
    assert (await _check().check(answer, "en", [without], make_bot())).unsupported
    assert not (await _check().check(answer, "en", [SECTION], make_bot())).flagged


async def test_invented_fact_in_markdown_link_is_still_caught() -> None:
    answer = "Managed services are explained in [our guide](https://evil.example/guide)."
    report = await _check().check(answer, "en", [SECTION], make_bot())
    assert report.unsupported


async def test_unrelated_markdown_sentence_is_still_unsupported() -> None:
    answer = "**Our cafeteria** serves excellent lunches every single weekday."
    report = await _check().check(answer, "en", [SECTION], make_bot())
    assert report.unsupported == [0]


@pytest.mark.parametrize("answer", ["", "**", "- ", "1. ", "[]("])
async def test_degenerate_markdown_does_not_crash(answer: str) -> None:
    await _check().check(answer, "en", [SECTION], make_bot())
