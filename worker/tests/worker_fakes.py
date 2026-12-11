"""Fake DNS and fake websites for crawler and processing tests."""

from __future__ import annotations

import ipaddress
import re

import httpx
from scb_worker.processing import TokenCounter, UrlGuard, WebCrawler
from scb_worker.processing.crawler import Resolver
from scb_worker.processing.errors import FetchError

HTML = "text/html; charset=utf-8"


class FakeResolver(Resolver):
    """Maps host names to addresses; unknown hosts resolve to a public address."""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = table or {}

    async def resolve(self, host: str, port: int) -> list[str]:
        if host in self.table:
            return self.table[host]
        if host == "localhost":
            return ["127.0.0.1"]
        try:
            ipaddress.ip_address(host)
            return [host]  # a literal address resolves to itself
        except ValueError:
            pass
        if host.startswith("nx"):
            raise FetchError("not found")
        return ["93.184.216.34"]


class Site:
    """A fake website keyed by (host, path)."""

    def __init__(self) -> None:
        self.pages: dict[tuple[str, str], tuple[int, str, bytes, dict[str, str]]] = {}
        self.requests: list[tuple[str, str]] = []

    def add(
        self,
        host: str,
        path: str,
        body: str | bytes,
        ctype: str = HTML,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        data = body.encode() if isinstance(body, str) else body
        self.pages[(host, path)] = (status, ctype, data, headers or {})

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"].split(":")[0]
        key = (host, request.url.path)
        self.requests.append(key)
        if key not in self.pages:
            return httpx.Response(404, text="nope")
        status, ctype, body, extra = self.pages[key]
        return httpx.Response(status, content=body, headers={"content-type": ctype, **extra})

    def crawler(self, resolver: Resolver | None = None) -> WebCrawler:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return WebCrawler(UrlGuard(resolver or FakeResolver()), client)

    def hosts_requested(self) -> set[str]:
        return {host for host, _ in self.requests}


def page(*links: str, text: str = "hello") -> str:
    anchors = "".join(f'<a href="{href}">x</a>' for href in links)
    return f"<html><head><title>T</title></head><body><p>{text}</p>{anchors}</body></html>"


class WordCounter(TokenCounter):
    """One token per whitespace-separated word, so chunking tests need no tokenizer."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def count(self, text: str) -> int:
        self.calls += 1
        return len(text.split())

    def truncate(self, text: str, max_tokens: int) -> str:
        spans = [m.span() for m in re.finditer(r"\S+", text)]
        if len(spans) <= max_tokens:
            return text
        return text[: spans[max_tokens - 1][1]] if max_tokens > 0 else ""

    def tail(self, text: str, max_tokens: int) -> str:
        spans = [m.span() for m in re.finditer(r"\S+", text)]
        if len(spans) <= max_tokens:
            return text
        return text[spans[-max_tokens][0] :] if max_tokens > 0 else ""
