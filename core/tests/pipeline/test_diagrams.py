"""Mermaid diagrams in answers: prompt rules, grounding, judge data and the pipeline."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError
from scb_core.bots import BotConfig, BotView
from scb_core.pipeline.diagrams import DiagramText
from scb_core.pipeline.grounding import GroundingCheck, SentenceSplitter
from scb_core.pipeline.judge import JudgeAgent, JudgeContext
from scb_core.pipeline.models import ChatTurn, Passage, ReplyLabel
from scb_core.pipeline.reply import AnswerBrief, AnswerContext
from scb_core.screening import SensitivityScanner
from scb_core.testing import ScriptedModel

from .conftest import PipelineKit, hash_embedder, make_bot

FENCE = "```"
ONBOARDING = Passage(
    id=UUID(int=201),
    text="To get started, create an account, then verify your email address. Team plan "
    "customers invite teammates; everyone else starts a free trial.",
    headings=["Onboarding"],
)
GROUNDED_DIAGRAM = (
    f"{FENCE}mermaid\nflowchart LR\n  A[Create an account] --> B[Verify your email address]\n"
    f"  B --> C{{Team plan customers?}}\n  C -->|Yes| D[Invite teammates]\n"
    f"  C -->|No| E[Start a free trial]\n{FENCE}"
)
INVENTED_DIAGRAM = (
    f"{FENCE}mermaid\nflowchart TD\n  A[Pay the SOC2 audit fee] --> B[Receive lifetime "
    f"discount 75%]\n  B --> C[Call the CEO hotline]\n{FENCE}"
)
INTRO = "To get started, create an account, then verify your email address."
DIAGRAMS = DiagramText()


def _check() -> GroundingCheck:
    return GroundingCheck(hash_embedder(), SensitivityScanner())


def _context(bot: BotView) -> AnswerContext:
    return AnswerContext.build(bot, "", [ONBOARDING], [], 1600)


# ------------------------------------------------------------------ DiagramText


def test_parts_keep_text_and_whole_blocks_in_order() -> None:
    text = f"{INTRO}\n{GROUNDED_DIAGRAM}\nThat's all."
    parts = DIAGRAMS.parts(text)
    assert [p.diagram for p in parts] == [False, True, False]
    assert parts[1].text == GROUNDED_DIAGRAM
    assert "".join(p.text for p in parts) == text


def test_labels_drop_syntax_ids_and_keywords() -> None:
    labels = DIAGRAMS.labels(GROUNDED_DIAGRAM)
    assert labels == (
        "Create an account. Verify your email address. Team plan customers?. Yes. "
        "Invite teammates. No. Start a free trial"
    )
    for syntax in ("flowchart", "LR", "-->", "[", "|"):
        assert syntax not in labels


def test_labels_of_sequence_and_state_diagrams() -> None:
    sequence = (
        f"{FENCE}mermaid\nsequenceDiagram\n  participant V as Visitor\n  actor W as Widget\n"
        f"  V->>W: Types a question\n  W-->>V: Shows the answer\n  Note over W: Checks it\n"
        f"  loop Every message\n  end\n{FENCE}"
    )
    assert DIAGRAMS.labels(sequence) == (
        "Visitor. Widget. Types a question. Shows the answer. Checks it. Every message"
    )
    state = (
        f"{FENCE}mermaid\nstateDiagram-v2\n  [*] --> Draft\n  Draft --> Review : submit\n{FENCE}"
    )
    assert DIAGRAMS.labels(state) == "Draft. Review. submit"


@pytest.mark.parametrize(
    "text",
    ["", "no diagram here", f"{FENCE}python\nprint(1)\n{FENCE}", "mermaid without fences"],
)
def test_text_without_a_closed_mermaid_block_is_all_prose(text: str) -> None:
    assert all(not p.diagram for p in DIAGRAMS.parts(text))
    assert DIAGRAMS.without_unclosed(text) == text


def test_empty_mermaid_block_is_not_a_diagram_and_is_dropped() -> None:
    empty = f"Intro.\n{FENCE}mermaid\n{FENCE}"
    assert all(not p.diagram for p in DIAGRAMS.parts(empty))
    assert DIAGRAMS.without_unclosed(empty) == "Intro."


def test_unclosed_block_is_dropped_and_closed_ones_kept() -> None:
    cut = f"{INTRO}\n{FENCE}mermaid\nflowchart LR\n  A[Create an acc"
    assert DIAGRAMS.without_unclosed(cut) == INTRO
    both = f"{INTRO}\n{GROUNDED_DIAGRAM}\nMore.\n{FENCE}mermaid\nflowchart LR\n  A --"
    assert DIAGRAMS.without_unclosed(both) == f"{INTRO}\n{GROUNDED_DIAGRAM}\nMore."


def test_absurd_diagram_input_stays_bounded() -> None:
    huge = (
        f"{FENCE}mermaid\nflowchart LR\n"
        + "\n".join(f"  A{i}[Step {i}] --> A{i + 1}" for i in range(3000))
        + f"\n{FENCE}"
    )
    labels = DIAGRAMS.labels(huge)
    assert labels.startswith("Step 0. Step 1")
    assert DIAGRAMS.labels(f"{FENCE}mermaid\n{FENCE}") == ""
    assert DIAGRAMS.labels("--> --> [] () {} ||") == ""


# ------------------------------------------------------------------ splitter + grounding


def test_splitter_treats_a_diagram_as_one_unit_and_rebuilds_it_intact() -> None:
    splitter = SentenceSplitter()
    text = f"{INTRO} Second sentence.\n{GROUNDED_DIAGRAM}\nLast one."
    parts = splitter.parts(text)
    assert [p.diagram for p in parts] == [False, False, True, False]
    assert splitter.split(text)[2] == DIAGRAMS.labels(GROUNDED_DIAGRAM)
    assert splitter.join(parts) == f"{INTRO} Second sentence.\n{GROUNDED_DIAGRAM}\nLast one."
    assert splitter.join([parts[2]]) == GROUNDED_DIAGRAM


async def test_grounded_diagram_passes_the_cheap_check() -> None:
    report = await _check().check(f"{INTRO}\n{GROUNDED_DIAGRAM}", "en", [ONBOARDING], make_bot())
    assert [s.diagram for s in report.sentences] == [False, True]
    assert not report.flagged, report


async def test_diagram_syntax_alone_is_never_a_missing_fact() -> None:
    report = await _check().check(GROUNDED_DIAGRAM, "en", [ONBOARDING], make_bot())
    assert report.sentences[0].missing_facts == []


async def test_invented_diagram_content_is_flagged() -> None:
    report = await _check().check(f"{INTRO}\n{INVENTED_DIAGRAM}", "en", [ONBOARDING], make_bot())
    diagram = report.sentences[1]
    assert diagram.diagram and not diagram.supported
    assert {"SOC2", "75%"} <= set(diagram.missing_facts)
    assert report.unsupported == [1]


async def test_secrets_inside_a_diagram_are_still_screened() -> None:
    secret = f"{FENCE}mermaid\nflowchart LR\n  A[api_key=sk-live-1234567890abcdefghijkl]\n{FENCE}"
    report = await _check().check(f"{INTRO}\n{secret}", "en", [ONBOARDING], make_bot())
    assert report.sensitivity_reasons


def test_judge_sees_which_sentence_is_a_diagram() -> None:
    ctx = JudgeContext(
        bot=make_bot(),
        sentences=[INTRO, DIAGRAMS.labels(INVENTED_DIAGRAM)],
        passages=[ONBOARDING],
        diagram_sentences=[1],
    )
    data = json.loads(JudgeAgent.prompt(ctx).split("\n", 1)[1])
    assert data["answer_sentences"][0] == {"n": 0, "text": INTRO}
    assert data["answer_sentences"][1]["diagram"] is True
    assert "diagram" in JudgeAgent.INSTRUCTIONS


# ------------------------------------------------------------------ prompt + toggle


def test_prompt_has_the_diagram_rules_by_default() -> None:
    prompt = AnswerBrief().instructions(_context(make_bot()))
    assert "```mermaid" in prompt
    for rule in (
        "must come from the passages",
        "flowchart",
        "sequenceDiagram",
        "12 nodes",
        "%%{init}%%",
        "click",
        "No links",
        "Always close the block",
        "character limit",
    ):
        assert rule in prompt, rule


def test_prompt_omits_diagrams_when_switched_off() -> None:
    prompt = AnswerBrief().instructions(_context(make_bot(diagrams=False)))
    assert "mermaid" not in prompt.lower()
    assert "diagram" not in prompt.lower()


@pytest.mark.parametrize("value", ["yes", 1, None, "false"])
def test_diagram_switch_is_strictly_boolean(value: Any) -> None:
    with pytest.raises(ValidationError):
        BotConfig.model_validate({"diagrams": value})


def test_diagram_switch_defaults_on_and_round_trips() -> None:
    assert BotConfig().diagrams is True
    off = BotConfig.model_validate({"diagrams": False})
    assert BotConfig.model_validate(off.model_dump(mode="json")).diagrams is False


# ------------------------------------------------------------------ pipeline


def _answered(answer: str) -> dict[str, Any]:
    return {"label": "answered", "language": "en", "answer": answer, "cited_passage_ids": ["P1"]}


def _kit(answer: str, judge: ScriptedModel | None = None) -> PipelineKit:
    kit = PipelineKit(ScriptedModel(_answered(answer)), judge)
    kit.retriever.passages = [ONBOARDING]
    return kit


def _turn(bot: BotView) -> ChatTurn:
    return ChatTurn(bot=bot, session_id="s1", message="How do I get started?")


async def test_grounded_diagram_reaches_the_visitor_untouched() -> None:
    kit = _kit(f"{INTRO}\n{GROUNDED_DIAGRAM}")
    reply = await kit.pipeline.respond(_turn(make_bot()))
    assert reply.label is ReplyLabel.ANSWERED
    assert reply.text == f"{INTRO}\n{GROUNDED_DIAGRAM}"
    assert kit.judge.calls == 0


async def test_judge_rejecting_a_diagram_drops_it_whole_and_keeps_the_text() -> None:
    judge = ScriptedModel({"verdict": "unsupported", "problem_sentences": [1]}, name="judge-model")
    kit = _kit(f"{INTRO}\n{INVENTED_DIAGRAM}", judge)
    reply = await kit.pipeline.respond(_turn(make_bot()))
    assert reply.label is ReplyLabel.ANSWERED
    assert reply.text == INTRO
    assert "mermaid" not in reply.text


async def test_truncated_diagram_is_cut_before_grounding() -> None:
    kit = _kit(f"{INTRO}\n{FENCE}mermaid\nflowchart LR\n  A[Create an account] --> B[Ver")
    reply = await kit.pipeline.respond(_turn(make_bot()))
    assert reply.label is ReplyLabel.ANSWERED
    assert reply.text == INTRO


async def test_answer_that_is_only_an_unclosed_diagram_falls_back() -> None:
    kit = _kit(f"{FENCE}mermaid\nflowchart LR\n  A[Create")
    reply = await kit.pipeline.respond(_turn(make_bot()))
    assert reply.label is ReplyLabel.NOT_IN_KNOWLEDGE
