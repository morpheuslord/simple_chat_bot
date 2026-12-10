"""Cheap grounding and sensitivity check of an answered reply (no model call)."""

from __future__ import annotations

import logging
import math
import re

from pydantic import BaseModel, ConfigDict, Field

from scb_core.bots import BotView
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.pipeline.diagrams import AnswerPart, DiagramText
from scb_core.pipeline.models import GroundingReport, Passage, SentenceCheck
from scb_core.screening import SensitivityScanner

logger = logging.getLogger(__name__)


class GroundingPolicy(BaseModel):
    """Thresholds for the cheap check, tuned against test cases."""

    model_config = ConfigDict(frozen=True)

    min_similarity: float = Field(default=0.55, ge=-1, le=1)
    min_overlap: float = Field(default=0.35, ge=0, le=1)
    min_content_words: int = Field(default=3, ge=1)
    min_ascii_letter_share: float = Field(default=0.7, ge=0, le=1)


class SentenceSplitter:
    """Splits answer text into sentences, keeping list items separate.

    A ```mermaid block is one unit: it is checked by its labels, and kept or
    dropped whole, with its source untouched.
    """

    _BOUNDARY = re.compile(r"(?<=[.!?\u3002\uff01\uff1f])\s+|\n+")

    def __init__(self, diagrams: DiagramText | None = None) -> None:
        self._diagrams = diagrams or DiagramText()

    def split(self, text: str) -> list[str]:
        """The text each unit is checked by (a diagram's labels, for a diagram)."""
        return [
            self._diagrams.labels(part.text) if part.diagram else part.text
            for part in self.parts(text)
        ]

    def parts(self, text: str) -> list[AnswerPart]:
        """Sentences and whole diagram blocks, in answer order."""
        parts: list[AnswerPart] = []
        for part in self._diagrams.parts(text):
            if part.diagram:
                parts.append(part)
            else:
                parts += [
                    AnswerPart(s.strip())
                    for s in self._BOUNDARY.split(part.text)
                    if s and s.strip()
                ]
        return parts

    def join(self, parts: list[AnswerPart]) -> str:
        """Puts kept parts back together; diagrams keep their own lines."""
        out = ""
        for part in parts:
            if part.diagram:
                out = f"{out}\n{part.text}\n" if out else f"{part.text}\n"
            else:
                out = f"{out} {part.text}" if out and not out.endswith("\n") else out + part.text
        return out.strip()


class FactExtractor:
    """Finds "hard facts": numbers, percentages, prices, versions, dates, URLs,
    emails and product-like names."""

    _URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.IGNORECASE)
    _EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    _NUMBER = re.compile(r"\d+(?:[.,:/-]\d+)*\s?%?")
    _NAME = re.compile(
        r"\b(?:[A-Z][a-z]+[A-Z]\w*"  # CamelCase
        r"|[A-Z]{2,}\d*[A-Za-z]*"  # acronyms like SOC2, SSO
        r"|[A-Za-z]+\d+[A-Za-z\d]*)\b"  # letters with digits like S3, GPT4o
    )
    _CAPITALISED = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}\b")
    _COMMON = frozenset(
        """
        monday tuesday wednesday thursday friday saturday sunday january february march april
        may june july august september october november december english the this that these
        those there their they you your yes our we its it if when what which who how why
        please thanks hello
        """.split()
    )

    def extract(self, sentence: str) -> list[str]:
        facts: list[str] = []
        stripped = sentence
        for pattern in (self._URL, self._EMAIL):
            for match in pattern.findall(stripped):
                facts.append(match.rstrip(".,;:!?"))
            stripped = pattern.sub(" ", stripped)
        facts += [m.strip() for m in self._NUMBER.findall(stripped)]
        facts += self._NAME.findall(stripped)
        facts += [
            w for w in self._CAPITALISED.findall(stripped.strip()) if w.lower() not in self._COMMON
        ]
        return list(dict.fromkeys(f for f in facts if f))

    @staticmethod
    def canonical(text: str) -> str:
        """Lower-case, drop thousands separators, unify percent spelling."""
        text = text.casefold()
        text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
        text = re.sub(r"\s*(percent|per cent)\b", "%", text)
        return re.sub(r"\s+%", "%", text)


class GroundingCheck:
    """Checks each answer sentence against the passages it cites.

    A sentence passes when it is similar enough to one cited passage (local
    embeddings) and shares enough content words with that same passage. Hard
    facts must appear in the cited passages or the bot's own config. The
    whole answer is also screened for secrets and vulnerability talk.
    Non-English answers are always flagged: the embedding model is English-only.
    """

    _WORD = re.compile(r"[^\W_]+", re.UNICODE)
    _STOPWORDS = frozenset(
        """
        about above after again against all also and any are because been before being below
        between both but can could did does doing down during each few for from further had has
        have having her here hers herself him himself his how into its itself just let more most
        much must not now off once only other our ours out over own same she should some such
        than that the their them then there these they this those through too under until very
        was were what when where which while who whom why will with would you your yours
        yourself use used using get gets via per can may might
        """.split()
    )
    _COURTESY = re.compile(
        r"\b(happy to help|glad to help|let me know|feel free|hope (this|that) helps|"
        r"any other questions|anything else|reach out|get in touch|contact (us|our)|book a demo)\b",
        re.IGNORECASE,
    )

    def __init__(
        self,
        embedder: KnowledgeEmbedder,
        scanner: SensitivityScanner,
        policy: GroundingPolicy | None = None,
        splitter: SentenceSplitter | None = None,
        facts: FactExtractor | None = None,
    ) -> None:
        self._embedder = embedder
        self._scanner = scanner
        self._policy = policy or GroundingPolicy()
        self._splitter = splitter or SentenceSplitter()
        self._facts = facts or FactExtractor()

    def sentences(self, answer: str) -> list[str]:
        return self._splitter.split(answer)

    def without(self, answer: str, dropped: set[int]) -> str:
        """The answer minus the numbered sentences (or whole diagrams) in `dropped`."""
        parts = self._splitter.parts(answer)
        return self._splitter.join([p for i, p in enumerate(parts) if i not in dropped])

    async def check(
        self, answer: str, language: str, cited: list[Passage], bot: BotView
    ) -> GroundingReport:
        sentences = self.sentences(answer)
        diagrams = {i for i, part in enumerate(self._splitter.parts(answer)) if part.diagram}
        screen = self._scanner.scan(answer, bot.config.restricted_patterns)
        non_english = self._non_english(answer, language)
        haystack = self._facts.canonical(
            " ".join(
                [p.text + " " + " ".join(p.headings) for p in cited] + [self._config_text(bot)]
            )
        )
        passage_words = [self._content_words(p.text + " " + " ".join(p.headings)) for p in cited]
        config_words = self._content_words(self._config_text(bot))

        checks: list[SentenceCheck] = []
        to_embed: list[int] = []
        for index, sentence in enumerate(sentences):
            missing = [
                f for f in self._facts.extract(sentence) if self._facts.canonical(f) not in haystack
            ]
            words = self._content_words(sentence)
            skipped = (
                len(words) < self._policy.min_content_words
                or bool(self._COURTESY.search(sentence))
                or (bool(words) and words <= config_words)
            )
            checks.append(
                SentenceCheck(
                    index=index,
                    text=sentence,
                    skipped=skipped,
                    missing_facts=missing,
                    supported=not missing,
                    diagram=index in diagrams,
                )
            )
            if not skipped and not non_english:
                to_embed.append(index)

        embedding_failed = False
        if to_embed and cited:
            try:
                similarities = await self._similarities([sentences[i] for i in to_embed], cited)
            except Exception as exc:  # local model trouble: let the judge decide
                logger.warning("grounding embedding failed: %s", type(exc).__name__)
                embedding_failed = True
                similarities = [[0.0] * len(cited) for _ in to_embed]
            for row, index in zip(similarities, to_embed, strict=True):
                self._score(checks[index], row, passage_words)
        elif to_embed:
            for index in to_embed:
                checks[index].supported = False

        return GroundingReport(
            sentences=checks,
            sensitivity_reasons=list(screen.reasons) if screen.flagged else [],
            non_english=non_english,
            embedding_failed=embedding_failed,
        )

    def _score(
        self, check: SentenceCheck, sims: list[float], passage_words: list[set[str]]
    ) -> None:
        """Best passage that is both similar and shares enough words."""
        words = self._content_words(check.text)
        best_sim, best_overlap, grounded = 0.0, 0.0, False
        for sim, pwords in zip(sims, passage_words, strict=True):
            overlap = len(words & pwords) / len(words) if words else 0.0
            if sim >= self._policy.min_similarity and overlap >= self._policy.min_overlap:
                grounded = True
            if (sim, overlap) > (best_sim, best_overlap):
                best_sim, best_overlap = sim, overlap
        check.similarity = round(best_sim, 4)
        check.overlap = round(best_overlap, 4)
        check.supported = grounded and not check.missing_facts

    async def _similarities(self, sentences: list[str], cited: list[Passage]) -> list[list[float]]:
        missing = [p.text for p in cited if not p.embedding]
        vectors = await self._embedder.embed_documents(sentences + missing)
        sentence_vectors, fresh = vectors[: len(sentences)], iter(vectors[len(sentences) :])
        passage_vectors = [p.embedding if p.embedding else next(fresh) for p in cited]
        return [[self._cosine(s, p) for p in passage_vectors] for s in sentence_vectors]

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        if len(a) != len(b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
        return dot / norm if norm else 0.0

    def _content_words(self, text: str) -> set[str]:
        return {
            w
            for w in (m.casefold() for m in self._WORD.findall(text))
            if len(w) >= 3 and w not in self._STOPWORDS
        }

    def _non_english(self, answer: str, language: str) -> bool:
        if not language.strip().lower().startswith("en"):
            return True
        letters = [c for c in answer if c.isalpha()]
        if not letters:
            return False
        ascii_share = sum(c.isascii() for c in letters) / len(letters)
        return ascii_share < self._policy.min_ascii_letter_share

    @staticmethod
    def _config_text(bot: BotView) -> str:
        config = bot.config
        parts = [
            bot.name,
            config.persona,
            config.purpose,
            config.instructions,
            config.sales.contact,
        ]
        parts += [f"{c.label} {c.url}" for c in config.sales.cta_links]
        return " ".join(p for p in parts if p)
