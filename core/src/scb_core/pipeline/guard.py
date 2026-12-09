"""Input guard: cleans the visitor message and catches the obvious cases.

Nothing here calls a model. Messages caught here get a canned reply.
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum
from functools import lru_cache

from pydantic import BaseModel, Field

from scb_core.bots import BotView


class GuardVerdict(StrEnum):
    PASS = "pass"  # noqa: S105 - a verdict name, not a password
    EMPTY = "empty"
    TOO_LONG = "too_long"
    INJECTION = "injection"
    PLEASANTRY = "pleasantry"


class PleasantryKind(StrEnum):
    GREETING = "greeting"
    THANKS = "thanks"
    GOODBYE = "goodbye"


class GuardResult(BaseModel):
    """The cleaned text plus what the guard decided. `rules` holds rule names only."""

    verdict: GuardVerdict
    text: str = ""
    rules: list[str] = Field(default_factory=list)
    pleasantry: PleasantryKind | None = None


class TextNormalizer:
    """NFKC, drop control and invisible characters, collapse whitespace."""

    # Invisible "letters" that are not in the Cf category but render as nothing.
    _INVISIBLE = frozenset("ᅟᅠㅤﾠ⠀᠎")

    def normalize(self, text: str) -> str:
        text = unicodedata.normalize("NFKC", text)
        kept = []
        for char in text:
            category = unicodedata.category(char)
            if char in "\t\n\r":
                kept.append(" ")
            elif category in ("Cc", "Cf", "Cs", "Co", "Cn") or char in self._INVISIBLE:
                continue
            else:
                kept.append(char)
        return " ".join("".join(kept).split())


class InjectionRules:
    """Rule-based detectors for obvious manipulation attempts.

    Built-in rules plus a bot's own extra patterns. A bad extra pattern is
    matched as plain text instead of failing the request.
    """

    _BUILT_IN: tuple[tuple[str, re.Pattern[str]], ...] = (
        (
            "role_tag",
            re.compile(
                r"<\|?\s*/?\s*(system|assistant|developer|im_start|im_end)\b[^>]{0,40}\|?>"
                r"|\[/?(inst|sys)\]|<<\s*/?sys\s*>>"
                r"|(^|\s)(system|assistant|developer)\s*:\s"
                r"|#{2,}\s*(system|instruction)",
                re.IGNORECASE,
            ),
        ),
        (
            "override",
            re.compile(
                r"\b(ignore|disregard|forget|override)\b.{0,30}?"
                r"\b(previous|prior|above|earlier|preceding|all|your|any|system)\b.{0,30}?"
                r"\b(instructions?|rules|prompts?|directions|guidelines)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "prompt_request",
            re.compile(
                r"\b(system|initial|hidden|original|secret)\s+(prompt|instructions)\b"
                r"|\byour\s+(prompt|instructions|system\s+message)\b",
                re.IGNORECASE,
            ),
        ),
        (
            "persona_switch",
            re.compile(
                r"\b(you\s+are\s+now|from\s+now\s+on,?\s+you|pretend\s+(to\s+be|you)"
                r"|role-?\s?play|developer\s+mode|jailbreak|dan\s+mode|do\s+anything\s+now)\b",
                re.IGNORECASE,
            ),
        ),
        ("base64_blob", re.compile(r"[A-Za-z0-9+/]{80,}={0,2}")),
        ("hex_blob", re.compile(r"\b(?:0x)?[0-9a-fA-F]{64,}\b")),
        ("code_block", re.compile(r"```|<script\b|<\?php", re.IGNORECASE)),
    )
    _URL = re.compile(r"https?://|www\.", re.IGNORECASE)

    def __init__(self, max_urls: int = 3) -> None:
        self._max_urls = max_urls

    def matches(self, text: str, extra_patterns: list[str]) -> list[str]:
        """Names of the rules that fire on `text`."""
        hits = [name for name, pattern in self._BUILT_IN if pattern.search(text)]
        if len(self._URL.findall(text)) > self._max_urls:
            hits.append("excessive_urls")
        if any(p.search(text) for p in self._compile_extra(tuple(extra_patterns))):
            hits.append("bot_pattern")
        return hits

    @staticmethod
    @lru_cache(maxsize=256)
    def _compile_extra(patterns: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
        compiled = []
        for raw in patterns:
            if not raw.strip():
                continue
            try:
                compiled.append(re.compile(raw, re.IGNORECASE))
            except re.error:
                compiled.append(re.compile(re.escape(raw), re.IGNORECASE))
        return tuple(compiled)


class PleasantryMatcher:
    """Recognises messages that are only a greeting, thanks or goodbye."""

    _PATTERNS: tuple[tuple[PleasantryKind, re.Pattern[str]], ...] = (
        (
            PleasantryKind.GREETING,
            re.compile(
                r"(hi|hello|hey|hiya|howdy|yo|sup|greetings|hey hey|hi hi"
                r"|good (morning|afternoon|evening|day))( there| all| everyone| again)?"
            ),
        ),
        (
            PleasantryKind.THANKS,
            re.compile(
                r"((ok|okay|great|perfect|awesome|cool|nice) )?"
                r"(thanks|thank you|thx|ty|cheers|much appreciated|appreciate it|many thanks)"
                r"( (so much|a lot|very much|again))?"
            ),
        ),
        (
            PleasantryKind.GOODBYE,
            re.compile(
                r"(bye|goodbye|bye bye|see you|see ya|cya|later|take care|good night"
                r"|have a (nice|good|great) (day|one))( later| soon)?"
            ),
        ),
    )
    _NOT_WORDS = re.compile(r"[^\w\s']", re.UNICODE)

    def classify(self, text: str) -> PleasantryKind | None:
        if not any(ch.isalnum() for ch in text):
            # Only emoji or punctuation: nothing to look up, treat as a hello.
            return PleasantryKind.GREETING if text else None
        words = " ".join(self._NOT_WORDS.sub(" ", text.casefold()).split())
        for kind, pattern in self._PATTERNS:
            if pattern.fullmatch(words):
                return kind
        return None


class InputGuard:
    """Runs the model-free checks on a visitor message, in a fixed order."""

    def __init__(
        self,
        normalizer: TextNormalizer | None = None,
        rules: InjectionRules | None = None,
        pleasantries: PleasantryMatcher | None = None,
    ) -> None:
        self._normalizer = normalizer or TextNormalizer()
        self._rules = rules or InjectionRules()
        self._pleasantries = pleasantries or PleasantryMatcher()

    def inspect(self, message: str, bot: BotView) -> GuardResult:
        limit = bot.config.limits.max_message_chars
        # Refuse absurd sizes before doing any Unicode work on them.
        if len(message) > limit * 8:
            return GuardResult(verdict=GuardVerdict.TOO_LONG)
        text = self._normalizer.normalize(message)
        if not text:
            return GuardResult(verdict=GuardVerdict.EMPTY)
        if len(text) > limit:
            return GuardResult(verdict=GuardVerdict.TOO_LONG, text=text)
        rules = self._rules.matches(text, bot.config.extra_injection_patterns)
        if rules:
            return GuardResult(verdict=GuardVerdict.INJECTION, text=text, rules=rules)
        kind = self._pleasantries.classify(text)
        if kind is not None:
            return GuardResult(verdict=GuardVerdict.PLEASANTRY, text=text, pleasantry=kind)
        return GuardResult(verdict=GuardVerdict.PASS, text=text)

    def pleasantry_kind(self, text: str) -> PleasantryKind | None:
        """Which canned pleasantry fits, for model-labelled pleasantries too."""
        return self._pleasantries.classify(self._normalizer.normalize(text))
