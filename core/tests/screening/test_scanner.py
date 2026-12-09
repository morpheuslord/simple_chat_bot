import time

import pytest

from scb_core.screening import SensitivityScanner


@pytest.fixture(scope="module")
def scanner() -> SensitivityScanner:
    return SensitivityScanner()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("key AKIAIOSFODNN7EXAMPLE here", "aws access key"),
        ("sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123", "openai/anthropic style key"),
        ("ghp_" + "a1B2" * 10, "code host token"),
        ("xoxb-123456789012-abcdefabcdef", "slack token"),
        ("AIza" + "A" * 35, "google api key"),
        ("sk_live_" + "x" * 24, "stripe key"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.SflKxwRJSMeKKF2QT4fw", "jwt"),
        ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456", "bearer token"),
        ("-----BEGIN RSA PRIVATE KEY-----", "private key"),
        ("-----BEGIN PRIVATE KEY-----", "private key"),
        ("DB_PASSWORD = hunter2hunter2", "password or secret in config"),
        ("api_key: abcd1234", "password or secret in config"),
        ("postgresql+asyncpg://scb:scb@db:5432/app", "connection string"),
        ("connect to 10.0.3.7 now", "private ip address"),
        ("host 192.168.1.20", "private ip address"),
        ("host 172.20.0.5", "private ip address"),
        ("see http://127.0.0.1:8080", "private ip address"),
        ("vault.internal is down", "internal hostname"),
        ("db1.corp and printer.local", "internal hostname"),
        ("open /etc/passwd", "file path"),
        (r"C:\Users\bob\secret.txt", "file path"),
        ("Traceback (most recent call last):", "stack trace"),
        ('File "/app/main.py", line 12', "stack trace"),
        ("at com.acme.Foo.bar(Foo.java:42)", "stack trace"),
        ("see CVE-2024-12345", "cve identifier"),
        ("this is an exploit", "vulnerability language"),
        ("auth bypass found", "vulnerability language"),
        ("a zero-day issue", "vulnerability language"),
        ("SQL injection risk", "vulnerability language"),
        ("known misconfiguration", "vulnerability language"),
    ],
)
def test_flags_sensitive_text(scanner: SensitivityScanner, text: str, reason: str) -> None:
    result = scanner.scan(text)
    assert result.flagged
    assert any(reason in r for r in result.reasons), result.reasons


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Our pricing starts at $20 per month and includes email support.",
        "Visit https://example.com/docs/getting-started for details.",
        "Call us on 555-0100 between 9 and 5.",
        "Public server at 8.8.8.8 and 172.32.0.1 and 11.0.0.1.",
        "The password reset page lets you change your login.",
        "Version 1.10.2.3 shipped; we ship local pickup options.",
        "Use our REST API with a token from your dashboard.",
        "Café ☕ 日本語 текст",
    ],
)
def test_clean_text_passes(scanner: SensitivityScanner, text: str) -> None:
    result = scanner.scan(text)
    assert not result.flagged, result.reasons
    assert result.reasons == []


def test_extra_patterns(scanner: SensitivityScanner) -> None:
    assert scanner.scan("our roadmap for 2027", ["roadmap"]).flagged
    assert scanner.scan("Project ATLAS-42", [r"atlas-\d+"]).flagged
    assert not scanner.scan("nothing here", ["roadmap"]).flagged


def test_extra_patterns_odd_input(scanner: SensitivityScanner) -> None:
    assert not scanner.scan("text", ["", "   "]).flagged
    # invalid regex falls back to literal text
    assert scanner.scan("price (list", ["(list"]).flagged
    assert not scanner.scan("price list", ["(list"]).flagged


def test_nested_repeat_pattern_is_not_run_as_regex(scanner: SensitivityScanner) -> None:
    hostile = "a" * 5000 + "!"
    start = time.perf_counter()
    result = scanner.scan(hostile, ["(a+)+$"])
    assert time.perf_counter() - start < 1.0
    assert not result.flagged  # treated as the literal text "(a+)+$"


@pytest.mark.parametrize(
    "text",
    [
        "a" * 150_000,
        "AKIA" * 40_000,
        "10." * 60_000,
        "Bearer " + "a" * 150_000,
        "password=" + "x" * 150_000,
        "postgres://" + "a" * 150_000,
        "/etc/" + "a/" * 70_000,
        ".local" * 30_000,
        "at " + "x " * 70_000,
        "eyJ" + "A" * 150_000,
        "\x00" * 100_000,
    ],
)
def test_pathological_inputs_are_fast(scanner: SensitivityScanner, text: str) -> None:
    start = time.perf_counter()
    scanner.scan(text)
    assert time.perf_counter() - start < 2.0


def test_oversized_input_is_flagged_not_skipped(scanner: SensitivityScanner) -> None:
    result = scanner.scan("a" * 250_000)
    assert result.flagged
    assert "input too large to screen" in result.reasons


def test_secret_hidden_after_cap_still_flags() -> None:
    small = SensitivityScanner(max_chars=100)
    result = small.scan("a" * 200 + "AKIAIOSFODNN7EXAMPLE")
    assert result.flagged


def test_scan_is_repeatable(scanner: SensitivityScanner) -> None:
    first = scanner.scan("CVE-2024-1111 at 10.1.1.1")
    second = scanner.scan("CVE-2024-1111 at 10.1.1.1")
    assert first == second
    assert len(first.reasons) == 2
