"""GroundingCheck, FactExtractor, SentenceSplitter and ReplyRouter units."""

from __future__ import annotations

from uuid import UUID

import pytest
from scb_core.abuse.events import ScoringEvent
from scb_core.bots import BotSales, CtaLink
from scb_core.pipeline.grounding import FactExtractor, GroundingCheck, SentenceSplitter
from scb_core.pipeline.guard import GuardResult, GuardVerdict, PleasantryKind
from scb_core.pipeline.models import Passage, ReplyLabel
from scb_core.pipeline.router import ReplyRouter
from scb_core.screening import SensitivityScanner
from scb_core.testing import HashEmbeddingModel

from .conftest import PASSAGES, hash_embedder, make_bot

FACTS = FactExtractor()


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("It costs $1,200 per year.", ["1,200"]),
        ("Uptime is 99.9 % across regions.", ["99.9 %"]),
        ("Version 2.4.1 shipped on 2025-03-01.", ["2.4.1", "2025-03-01"]),
        ("Email sales@acme.example for details.", ["sales@acme.example"]),
        ("Docs live at https://docs.acme.example/start.", ["https://docs.acme.example/start"]),
        ("It integrates with SentinelX and AWS S3.", ["SentinelX", "AWS", "S3"]),
        ("We support Okta today.", ["Okta"]),
        ("this sentence has nothing hard in it", []),
    ],
)
def test_fact_extraction(sentence: str, expected: list[str]) -> None:
    facts = FACTS.extract(sentence)
    for fact in expected:
        assert fact in facts


def test_canonical_form_matches_thousands_and_percent_spellings() -> None:
    assert FACTS.canonical("1,200") in FACTS.canonical("costs 1200 dollars")
    assert FACTS.canonical("20 %") == FACTS.canonical("20 percent")


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("One. Two! Three?", 3),
        ("Pi is 3.14 exactly. Next.", 2),
        ("- item one\n- item two", 2),
        ("", 0),
        ("   \n\n  ", 0),
        ("句子一。句子二。", 1),  # no space after the full stop: kept together
    ],
)
def test_sentence_splitter(text: str, count: int) -> None:
    assert len(SentenceSplitter().split(text)) == count


def _check() -> GroundingCheck:
    return GroundingCheck(hash_embedder(), SensitivityScanner())


async def test_cta_and_courtesy_sentences_are_skipped() -> None:
    bot = make_bot(
        sales=BotSales(cta_links=[CtaLink(label="Book a demo", url="https://acme.example/demo")])
    )
    answer = (
        "Acme Shield encrypts all customer data at rest with AES-256. "
        "Happy to help! Book a demo at https://acme.example/demo."
    )
    report = await _check().check(answer, "en", [PASSAGES[0]], bot)
    assert not report.flagged
    assert [s.skipped for s in report.sentences] == [False, True, True]


async def test_unrelated_sentence_is_unsupported() -> None:
    answer = "Acme Shield encrypts all customer data at rest. Our cafeteria serves great lunches."
    report = await _check().check(answer, "en", [PASSAGES[0]], make_bot())
    assert report.unsupported == [1]


async def test_no_cited_passages_means_nothing_is_supported() -> None:
    report = await _check().check("Acme Shield encrypts all customer data.", "en", [], make_bot())
    assert report.flagged


async def test_passage_embeddings_are_reused_when_present() -> None:
    model = HashEmbeddingModel()
    passage = Passage(id=UUID(int=5), text="Backups run nightly to a second region.")
    with_vector = passage.model_copy(update={"embedding": model.vector(passage.text)})
    check = GroundingCheck(hash_embedder(model), SensitivityScanner())
    report = await check.check(
        "Backups run nightly to a second region.", "en", [with_vector], make_bot()
    )
    assert not report.flagged
    assert model.calls == 1


async def test_empty_answer_has_no_sentences() -> None:
    report = await _check().check("", "en", [PASSAGES[0]], make_bot())
    assert report.sentences == []
    assert not report.flagged


@pytest.mark.parametrize("language", ["de", "fr-FR", "", "zz"])
async def test_non_english_language_codes_flag(language: str) -> None:
    report = await _check().check("Acme Shield encrypts data.", language, [PASSAGES[0]], make_bot())
    assert report.non_english


# ------------------------------------------------------------------ router


def test_router_guard_paths() -> None:
    bot = make_bot()
    router = ReplyRouter()
    thanks = router.for_guard(
        GuardResult(verdict=GuardVerdict.PLEASANTRY, pleasantry=PleasantryKind.THANKS), bot
    )
    assert thanks.text == bot.config.messages.pleasantry_replies["thanks"]
    assert thanks.events == []
    injection = router.for_guard(GuardResult(verdict=GuardVerdict.INJECTION), bot)
    assert injection.events == [ScoringEvent.INJECTION]
    too_long = router.for_guard(GuardResult(verdict=GuardVerdict.TOO_LONG), bot)
    assert too_long.events == [ScoringEvent.PROTOCOL_VIOLATION]
    with pytest.raises(ValueError):
        router.for_guard(GuardResult(verdict=GuardVerdict.PASS), bot)


def test_router_refuses_canned_answered() -> None:
    with pytest.raises(ValueError):
        ReplyRouter().canned(ReplyLabel.ANSWERED, make_bot())


def test_missing_pleasantry_reply_falls_back_to_greeting() -> None:
    bot = make_bot()
    bot = bot.model_copy(
        update={
            "config": bot.config.model_copy(
                update={
                    "messages": bot.config.messages.model_copy(update={"pleasantry_replies": {}})
                }
            )
        }
    )
    reply = ReplyRouter().canned(ReplyLabel.PLEASANTRY, bot, pleasantry=PleasantryKind.GOODBYE)
    assert reply.text == bot.config.messages.greeting


def test_unavailable_has_no_events() -> None:
    reply = ReplyRouter().canned(ReplyLabel.UNAVAILABLE, make_bot())
    assert reply.events == []
