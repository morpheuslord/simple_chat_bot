"""Safe web fetching: SSRF guard, robots.txt, size and type limits, same-host crawling."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections import deque
from html.parser import HTMLParser
from typing import ClassVar
from urllib.parse import SplitResult, urldefrag, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, Field

from scb_worker.processing.errors import FetchError, UnsafeUrlError
from scb_worker.processing.html import CharsetDetector
from scb_worker.processing.limits import CrawlSettings


class FetchedPage(BaseModel):
    """One fetched HTML page, with the encoding its bytes were written in."""

    url: str
    html: bytes = Field(repr=False)
    title: str | None = None
    encoding: str = "utf-8"
    content_type: str = ""

    def text(self) -> str:
        return CharsetDetector().decode(self.html, self.content_type, self.encoding)


class CrawlResult(BaseModel):
    """Pages fetched plus the URLs that were skipped, with the reason."""

    pages: list[FetchedPage] = Field(default_factory=list)
    skipped: dict[str, str] = Field(default_factory=dict)


class Resolver:
    """DNS lookups, kept behind a class so tests can swap it."""

    async def resolve(self, host: str, port: int) -> list[str]:
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise FetchError(f"The host '{host}' could not be found.") from exc
        return list(dict.fromkeys(str(info[4][0]) for info in infos))


class UrlGuard:
    """Refuses URLs that could reach private, loopback, link-local or metadata addresses.

    Checks run after DNS resolution on every hop, and the caller connects to the
    returned address, so a name cannot flip to an internal address afterwards.
    """

    ALLOWED_SCHEMES: ClassVar[set[str]] = {"http", "https"}
    MAX_URL_LENGTH: ClassVar[int] = 2000

    def __init__(self, resolver: Resolver | None = None) -> None:
        self._resolver = resolver or Resolver()

    async def check(self, url: str) -> tuple[str, int, str]:
        """Return (host, port, ip to connect to) for a safe URL, else raise UnsafeUrlError."""
        if len(url) > self.MAX_URL_LENGTH:
            raise UnsafeUrlError("The URL is too long.")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise UnsafeUrlError("The URL is not valid.") from exc
        if parts.scheme not in self.ALLOWED_SCHEMES or not parts.hostname:
            raise UnsafeUrlError("Only http and https URLs are allowed.")
        if parts.username or parts.password:
            raise UnsafeUrlError("URLs with embedded credentials are not allowed.")
        port = port or (443 if parts.scheme == "https" else 80)
        addresses = await self._resolver.resolve(parts.hostname, port)
        if not addresses:
            raise FetchError(f"The host '{parts.hostname}' could not be found.")
        for address in addresses:
            if not self._is_public(address):
                raise UnsafeUrlError("The URL points to a private or internal address.")
        return parts.hostname, port, addresses[0]

    @staticmethod
    def _is_public(address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address.split("%")[0])
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            elif ip.sixtofour is not None:
                ip = ip.sixtofour
        return ip.is_global and not ip.is_multicast


class _PageParser(HTMLParser):
    """Collects the title and link targets of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 300:
            self.title += data


class WebCrawler:
    """Fetches one page, or crawls the same host breadth-first within limits."""

    HTML_TYPES: ClassVar[tuple[str, ...]] = ("text/html", "application/xhtml+xml")
    SKIP_EXTENSIONS: ClassVar[re.Pattern[str]] = re.compile(
        r"\.(?:pdf|zip|gz|tar|png|jpe?g|gif|webp|svg|ico|css|js|json|xml|mp[34]|avi|mov|woff2?|exe|dmg)$",
        re.IGNORECASE,
    )
    LOC: ClassVar[re.Pattern[str]] = re.compile(r"<loc>\s*([^<\s]{1,2000})\s*</loc>", re.IGNORECASE)
    MAX_ROBOTS_BYTES: ClassVar[int] = 512 * 1024
    MAX_SITEMAP_BYTES: ClassVar[int] = 5 * 1024 * 1024
    MAX_SITEMAP_CHILDREN: ClassVar[int] = 5

    def __init__(
        self,
        guard: UrlGuard | None = None,
        client: httpx.AsyncClient | None = None,
        charsets: CharsetDetector | None = None,
    ) -> None:
        self._guard = guard or UrlGuard()
        self._client = client
        self._charsets = charsets or CharsetDetector()

    async def fetch_page(self, url: str, settings: CrawlSettings | None = None) -> FetchedPage:
        """Fetch a single page after the robots.txt check."""
        settings = settings or CrawlSettings()
        async with self._session() as client:
            robots = await self._robots(client, url, settings)
            if not robots.can_fetch(settings.user_agent, url):
                raise FetchError("The site's robots.txt does not allow fetching this page.")
            return await self._fetch_html(client, url, settings)

    async def crawl(self, start_url: str, settings: CrawlSettings) -> CrawlResult:
        """Breadth-first crawl of the start URL's host. A failing start page raises."""
        result = CrawlResult()
        async with self._session() as client:
            robots = await self._robots(client, start_url, settings)
            if not robots.can_fetch(settings.user_agent, start_url):
                raise FetchError("The site's robots.txt does not allow crawling this site.")
            first = await self._fetch_html(client, start_url, settings)
            host = (urlsplit(first.url).hostname or "").lower()
            seen = {self._normalize(start_url), self._normalize(first.url)}
            queue: deque[tuple[str, int]] = deque()
            self._admit(result, first, 0, settings, host, seen, queue)
            if settings.use_sitemap:
                for url in await self._sitemap_urls(client, first.url, robots, settings, host):
                    if self._normalize(url) not in seen:
                        seen.add(self._normalize(url))
                        queue.append((url, settings.max_depth))
            while queue and len(result.pages) < settings.max_pages:
                url, depth = queue.popleft()
                if not robots.can_fetch(settings.user_agent, url):
                    result.skipped[url] = "blocked by robots.txt"
                    continue
                if settings.delay_s:
                    await asyncio.sleep(settings.delay_s)
                try:
                    page = await self._fetch_html(client, url, settings)
                except (FetchError, UnsafeUrlError) as exc:
                    result.skipped[url] = str(exc)
                    continue
                if (urlsplit(page.url).hostname or "").lower() != host:
                    result.skipped[url] = "redirected to another host"
                    continue
                self._admit(result, page, depth, settings, host, seen, queue)
        return result

    def _admit(
        self,
        result: CrawlResult,
        page: FetchedPage,
        depth: int,
        settings: CrawlSettings,
        host: str,
        seen: set[str],
        queue: deque[tuple[str, int]],
    ) -> None:
        result.pages.append(page)
        if depth >= settings.max_depth:
            return
        parser = _PageParser()
        try:
            parser.feed(page.text())
        except Exception:  # noqa: S110 - broken markup: keep the page, skip its links
            pass
        for link in parser.links:
            target = self._link_target(page.url, link, host)
            if target and self._normalize(target) not in seen:
                seen.add(self._normalize(target))
                queue.append((target, depth + 1))

    def _link_target(self, base: str, href: str, host: str) -> str | None:
        absolute = urldefrag(urljoin(base, href.strip()))[0]
        try:
            parts = urlsplit(absolute)
        except ValueError:
            return None
        if parts.scheme not in UrlGuard.ALLOWED_SCHEMES or (parts.hostname or "").lower() != host:
            return None
        if len(absolute) > UrlGuard.MAX_URL_LENGTH or self.SKIP_EXTENSIONS.search(parts.path):
            return None
        return absolute

    @staticmethod
    def _normalize(url: str) -> str:
        parts = urlsplit(urldefrag(url)[0])
        path = parts.path.rstrip("/") or "/"
        return f"{parts.scheme}://{(parts.netloc or '').lower()}{path}?{parts.query}"

    def _session(self) -> _ClientScope:
        return _ClientScope(self._client)

    async def _fetch_html(
        self, client: httpx.AsyncClient, url: str, settings: CrawlSettings
    ) -> FetchedPage:
        final_url, body, content_type = await self._get(
            client, url, settings, settings.max_page_bytes
        )
        if content_type.split(";")[0].strip().lower() not in self.HTML_TYPES:
            raise FetchError(f"The page is not HTML (got '{content_type or 'unknown'}').")
        encoding = self._charsets.detect(body, content_type)
        parser = _PageParser()
        try:
            parser.feed(self._charsets.decode(body, content_type, encoding))
        except Exception:  # noqa: S110 - title is optional
            pass
        return FetchedPage(
            url=final_url,
            html=body,
            title=" ".join(parser.title.split()) or None,
            encoding=encoding,
            content_type=content_type,
        )

    async def _get(
        self, client: httpx.AsyncClient, url: str, settings: CrawlSettings, max_bytes: int
    ) -> tuple[str, bytes, str]:
        """GET with manual, re-checked redirects. Returns (final url, body, content type)."""
        current = url
        for _ in range(settings.max_redirects + 1):
            host, port, ip = await self._guard.check(current)
            parts = urlsplit(current)
            target = self._pinned_url(parts, ip, port)
            headers = {"Host": parts.netloc, "User-Agent": settings.user_agent, "Accept": "*/*"}
            try:
                async with client.stream(
                    "GET",
                    target,
                    headers=headers,
                    extensions={"sni_hostname": host},
                    timeout=settings.request_timeout_s,
                    follow_redirects=False,
                ) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError("The server sent a redirect without a target.")
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        raise FetchError(
                            f"The server answered with status {response.status_code}.",
                            status=response.status_code,
                        )
                    declared = response.headers.get("content-length", "")
                    if declared.isdigit() and int(declared) > max_bytes:
                        raise FetchError("The page is too large.")
                    body = bytearray()
                    async for piece in response.aiter_bytes():
                        body += piece
                        if len(body) > max_bytes:
                            raise FetchError("The page is too large.")
                    return current, bytes(body), response.headers.get("content-type", "")
            except httpx.HTTPError as exc:
                raise FetchError(f"The page could not be fetched ({type(exc).__name__}).") from exc
        raise FetchError("Too many redirects.")

    @staticmethod
    def _pinned_url(parts: SplitResult, ip: str, port: int) -> str:
        shown = f"[{ip}]" if ":" in ip else ip
        query = f"?{parts.query}" if parts.query else ""
        return f"{parts.scheme}://{shown}:{port}{parts.path or '/'}{query}"

    async def _robots(
        self, client: httpx.AsyncClient, url: str, settings: CrawlSettings
    ) -> RobotFileParser:
        parts = urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        parser = RobotFileParser()
        try:
            _, body, _ = await self._get(client, robots_url, settings, self.MAX_ROBOTS_BYTES)
        except FetchError as exc:
            if exc.status is not None and 400 <= exc.status < 500:
                parser.parse([])  # no robots file: everything allowed
            else:
                parser.parse(["User-agent: *", "Disallow: /"])  # unreachable: be polite
            return parser
        parser.parse(body.decode("utf-8", errors="replace").splitlines())
        return parser

    async def _sitemap_urls(
        self,
        client: httpx.AsyncClient,
        base: str,
        robots: RobotFileParser,
        settings: CrawlSettings,
        host: str,
    ) -> list[str]:
        parts = urlsplit(base)
        roots = robots.site_maps() or [f"{parts.scheme}://{parts.netloc}/sitemap.xml"]
        urls: list[str] = []
        pending = list(roots)[: self.MAX_SITEMAP_CHILDREN]
        fetched = 0
        while pending and fetched < self.MAX_SITEMAP_CHILDREN:
            location = pending.pop(0)
            fetched += 1
            try:
                _, body, _ = await self._get(client, location, settings, self.MAX_SITEMAP_BYTES)
            except (FetchError, UnsafeUrlError):
                continue
            text = body.decode("utf-8", errors="replace")
            is_index = "<sitemapindex" in text[:2000].lower()
            for loc in self.LOC.findall(text):
                if is_index:
                    pending.append(loc)
                else:
                    target = self._link_target(base, loc, host)
                    if target:
                        urls.append(target)
        return urls[: settings.max_pages]


class _ClientScope:
    """Uses the injected client as is, or opens (and closes) a private one."""

    def __init__(self, client: httpx.AsyncClient | None) -> None:
        self._injected = client
        self._own: httpx.AsyncClient | None = None

    async def __aenter__(self) -> httpx.AsyncClient:
        if self._injected is not None:
            return self._injected
        self._own = httpx.AsyncClient(
            verify=True, trust_env=False, limits=httpx.Limits(max_connections=4)
        )
        return self._own

    async def __aexit__(self, *exc: object) -> None:
        if self._own is not None:
            await self._own.aclose()
