"""Fast regex screen for secret-like text and vulnerability language."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import ClassVar, NamedTuple

from pydantic import BaseModel, Field


class ScreenResult(BaseModel):
    """Outcome of a scan. `reasons` explain why text was flagged."""

    flagged: bool = False
    reasons: list[str] = Field(default_factory=list)


class _Rule(NamedTuple):
    reason: str
    pattern: re.Pattern[str]


class SensitivityScanner:
    """Scans text against precompiled rules.

    Every rule uses bounded quantifiers, so scan time stays linear in the
    (capped) input. Text beyond `max_chars` is not scanned; it is flagged
    instead, so padding cannot be used to hide something.
    """

    MAX_CHARS: ClassVar[int] = 200_000
    MAX_EXTRA_PATTERN_LEN: ClassVar[int] = 200
    # A group with a repeat inside, itself repeated: the classic (a+)+ shape.
    _NESTED_REPEAT: ClassVar[re.Pattern[str]] = re.compile(r"\([^)]*[+*}][^)]*\)\s*[+*{]")

    # (name, regex, case_sensitive)
    _SECRET_RULES: ClassVar[list[tuple[str, str, bool]]] = [
        ("aws access key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", True),
        ("openai/anthropic style key", r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,200}", True),
        (
            "code host token",
            r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,255}\b|\bgithub_pat_[A-Za-z0-9_]{40,255}",
            True,
        ),
        ("slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,200}", True),
        ("google api key", r"\bAIza[0-9A-Za-z_\-]{35}\b", True),
        ("stripe key", r"\b[sr]k_(?:live|test)_[0-9A-Za-z]{16,99}\b", True),
        (
            "jwt",
            r"\beyJ[A-Za-z0-9_\-]{8,2000}\.eyJ[A-Za-z0-9_\-]{8,2000}\.[A-Za-z0-9_\-]{0,2000}",
            True,
        ),
        ("bearer token", r"\bbearer\s+[A-Za-z0-9._~+/\-]{20,500}=*", False),
        ("private key", r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----", True),
        (
            "password or secret in config",
            r"(?<![A-Za-z])(?:pass(?:word|wd)?|secret|api[_-]?key|token|auth[_-]?key|access[_-]?key)\b"
            r"[ \t]{0,5}[:=][ \t]{0,5}[\"']?[^\s\"']{4,200}",
            False,
        ),
        (
            "connection string",
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqps?|mssql)"
            r"(?:\+[a-z0-9]{1,20})?://[^\s/@]{1,200}@[^\s]{1,200}",
            False,
        ),
        (
            "private ip address",
            r"(?<![\d.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|127\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|169\.254\.\d{1,3}\.\d{1,3})(?![\d])",
            False,
        ),
        (
            "internal hostname",
            r"\b[a-z0-9][a-z0-9\-]{0,62}(?:\.[a-z0-9\-]{1,63}){0,5}\.(?:internal|local|corp|lan|intranet)\b",
            False,
        ),
        (
            "file path",
            r"(?<![\w/:.])(?:/(?:etc|var|home|root|usr|opt|srv|proc|tmp|mnt)/[\w.\-]{1,100}"
            r"(?:/[\w.\-]{1,100}){0,20}"
            r"|[A-Za-z]:\\(?:[\w.\- ]{1,100}\\){1,20}[\w.\-]{1,100}"
            r"|~/[\w.\-]{1,100}(?:/[\w.\-]{1,100}){0,20})",
            False,
        ),
        (
            "stack trace",
            r"Traceback \(most recent call last\)"
            r"|\bat [\w$.]{2,100}\([\w$.]{1,100}\.(?:java|kt|scala):\d+\)"
            r"|\bFile \"[^\"]{1,200}\", line \d+"
            r"|\bat \S{1,200} \(\S{1,200}:\d+:\d+\)"
            r"|\bException in thread\b",
            False,
        ),
    ]

    _VULNERABILITY_RULES: ClassVar[list[tuple[str, str, bool]]] = [
        ("cve identifier", r"\bCVE-\d{4}-\d{4,7}\b", False),
        (
            "vulnerability language",
            r"\b(?:exploit(?:s|ed|ing|able|ation)?|zero[- ]?days?|0[- ]?day"
            r"|vulnerabilit(?:y|ies)|misconfigur\w{0,12}"
            r"|(?:sql|command|code|xml|ldap|template|prompt)[- ]injection"
            r"|xss|csrf|ssrf|rce|remote code execution|privilege escalation|buffer overflow"
            r"|auth(?:entication|orization)? bypass|bypass(?:es|ed|ing)?|backdoor|payload"
            r"|unpatched|security hole|pentest\w{0,3}|penetration test\w{0,3})\b",
            False,
        ),
    ]

    def __init__(self, max_chars: int | None = None) -> None:
        self._max_chars = max_chars or self.MAX_CHARS
        self._rules = [
            self._build("secret", name, rx, cs) for name, rx, cs in self._SECRET_RULES
        ] + [
            self._build("vulnerability", name, rx, cs) for name, rx, cs in self._VULNERABILITY_RULES
        ]

    @staticmethod
    def _build(kind: str, name: str, rx: str, case_sensitive: bool) -> _Rule:
        return _Rule(f"{kind}: {name}", re.compile(rx, 0 if case_sensitive else re.IGNORECASE))

    def scan(self, text: str, extra_patterns: list[str] | None = None) -> ScreenResult:
        reasons: list[str] = []
        body = text
        if len(body) > self._max_chars:
            body = body[: self._max_chars]
            reasons.append("input too large to screen")
        for rule in self._rules:
            if rule.pattern.search(body):
                reasons.append(rule.reason)
        for raw in extra_patterns or []:
            compiled = self._compile_extra(raw)
            if compiled is not None and compiled.search(body):
                reasons.append(f"restricted: {raw.strip()[:60]}")
        return ScreenResult(flagged=bool(reasons), reasons=reasons)

    @classmethod
    @lru_cache(maxsize=512)
    def _compile_extra(cls, raw: str) -> re.Pattern[str] | None:
        """Caller patterns are regexes; unsafe or invalid ones fall back to plain text."""
        raw = raw.strip()[: cls.MAX_EXTRA_PATTERN_LEN]
        if not raw:
            return None
        if not cls._NESTED_REPEAT.search(raw):
            try:
                return re.compile(raw, re.IGNORECASE)
            except re.error:
                pass
        return re.compile(re.escape(raw), re.IGNORECASE)
