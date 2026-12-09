from __future__ import annotations

import httpx
import pytest

from scb_worker.processing import CrawlSettings, UrlGuard, WebCrawler
from scb_worker.processing.crawler import Resolver
from scb_worker.processing.errors import FetchError, UnsafeUrlError

HTML = "text/html; charset=utf-8"
FAST = CrawlSettings(delay_s=0)
CRAWL = CrawlSettings(delay_s=0, crawl=True)


class FakeResolver(Resolver):
    """Maps host names to addresses; unknown hosts resolve to a public address."""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = table or {}

    async def resolve(self, host: str, port: int) -> list[str]:
        if host in self.table:
            return self.table[host]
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


@pytest.fixture
def site() -> Site:
    s = Site()
    s.add("example.com", "/robots.txt", "", ctype="text/plain", status=404)
    return s


class TestUrlGuard:
    @pytest.mark.parametrize(
        "address",
        [
            "127.0.0.1",
            "10.1.2.3",
            "172.16.0.9",
            "192.168.1.1",
            "169.254.169.254",
            "0.0.0.0",  # noqa: S104
            "100.64.0.1",
            "224.0.0.1",
            "::1",
            "fe80::1",
            "fc00::1",
            "::ffff:127.0.0.1",
            "::ffff:10.0.0.1",
            "2002:7f00:0001::",
            "not-an-ip",
        ],
    )
    async def test_blocks_non_public_addresses(self, address: str) -> None:
        guard = UrlGuard(FakeResolver({"evil.test": [address]}))
        with pytest.raises(UnsafeUrlError):
            await guard.check("https://evil.test/")

    async def test_blocks_if_any_resolved_address_is_private(self) -> None:
        guard = UrlGuard(FakeResolver({"mixed.test": ["93.184.216.34", "10.0.0.1"]}))
        with pytest.raises(UnsafeUrlError):
            await guard.check("http://mixed.test/")

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://example.com/",
            "file:///etc/passwd",
            "gopher://example.com/",
            "javascript:alert(1)",
            "http://user:pw@example.com/",
            "http:///nohost",
            "http://example.com:99999/",
            "",
            "http://example.com/" + "a" * 3000,
        ],
    )
    async def test_rejects_bad_urls(self, url: str) -> None:
        with pytest.raises(UnsafeUrlError):
            await UrlGuard(FakeResolver()).check(url)

    async def test_literal_private_ip_url_is_blocked(self) -> None:
        guard = UrlGuard(FakeResolver({"127.0.0.1": ["127.0.0.1"], "2130706433": ["127.0.0.1"]}))
        for url in ("http://127.0.0.1/", "http://2130706433/"):
            with pytest.raises(UnsafeUrlError):
                await guard.check(url)

    async def test_public_address_returns_pinned_ip(self) -> None:
        host, port, ip = await UrlGuard(FakeResolver()).check("https://example.com/x")
        assert (host, port, ip) == ("example.com", 443, "93.184.216.34")

    async def test_real_resolver_blocks_localhost_and_ipv6_loopback(self) -> None:
        for url in ("http://localhost:8080/", "http://[::1]/", "http://127.0.0.1/"):
            with pytest.raises(UnsafeUrlError):
                await UrlGuard().check(url)


class TestFetchPage:
    async def test_fetches_html(self, site: Site) -> None:
        site.add("example.com", "/a", page(text="Hi"))
        result = await site.crawler().fetch_page("https://example.com/a", FAST)
        assert b"Hi" in result.html
        assert result.title == "T"

    async def test_connects_to_resolved_ip_with_host_header(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if request.url.path == "/robots.txt":
                return httpx.Response(404)
            return httpx.Response(200, text=page(), headers={"content-type": HTML})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        crawler = WebCrawler(UrlGuard(FakeResolver()), client)
        await crawler.fetch_page("https://example.com/a", FAST)
        assert seen[-1].url.host == "93.184.216.34"
        assert seen[-1].headers["host"] == "example.com"
        assert seen[-1].extensions["sni_hostname"] == "example.com"

    async def test_private_target_never_requested(self, site: Site) -> None:
        resolver = FakeResolver({"internal.test": ["10.0.0.5"]})
        with pytest.raises(UnsafeUrlError):
            await site.crawler(resolver).fetch_page("http://internal.test/", FAST)
        assert site.requests == []

    async def test_redirect_to_private_ip_is_blocked(self, site: Site) -> None:
        site.add("example.com", "/go", "", status=302, headers={"location": "http://evil.test/"})
        resolver = FakeResolver({"evil.test": ["169.254.169.254"]})
        with pytest.raises(UnsafeUrlError):
            await site.crawler(resolver).fetch_page("https://example.com/go", FAST)
        assert "evil.test" not in site.hosts_requested()

    async def test_redirect_to_literal_metadata_ip(self, site: Site) -> None:
        site.add(
            "example.com",
            "/go",
            "",
            status=301,
            headers={"location": "http://169.254.169.254/latest/meta-data/"},
        )
        resolver = FakeResolver({"169.254.169.254": ["169.254.169.254"]})
        with pytest.raises(UnsafeUrlError):
            await site.crawler(resolver).fetch_page("https://example.com/go", FAST)

    async def test_follows_safe_redirect(self, site: Site) -> None:
        site.add("example.com", "/old", "", status=301, headers={"location": "/new"})
        site.add("example.com", "/new", page(text="moved"))
        result = await site.crawler().fetch_page("https://example.com/old", FAST)
        assert result.url == "https://example.com/new"

    async def test_redirect_loop_stops(self, site: Site) -> None:
        site.add("example.com", "/a", "", status=302, headers={"location": "/b"})
        site.add("example.com", "/b", "", status=302, headers={"location": "/a"})
        with pytest.raises(FetchError, match="redirects"):
            await site.crawler().fetch_page("https://example.com/a", FAST)

    async def test_redirect_without_target(self, site: Site) -> None:
        site.add("example.com", "/a", "", status=302)
        with pytest.raises(FetchError):
            await site.crawler().fetch_page("https://example.com/a", FAST)

    @pytest.mark.parametrize("ctype", ["application/pdf", "image/png", "application/json", ""])
    async def test_non_html_rejected(self, site: Site, ctype: str) -> None:
        site.add("example.com", "/f", b"data", ctype=ctype)
        with pytest.raises(FetchError, match="not HTML"):
            await site.crawler().fetch_page("https://example.com/f", FAST)

    async def test_too_large_by_stream(self, site: Site) -> None:
        site.add("example.com", "/big", "x" * 5000)
        with pytest.raises(FetchError, match="too large"):
            await site.crawler().fetch_page(
                "https://example.com/big", CrawlSettings(delay_s=0, max_page_bytes=1000)
            )

    async def test_too_large_by_header(self, site: Site) -> None:
        site.add("example.com", "/big", "x", headers={"content-length": "999999999"})
        with pytest.raises(FetchError, match="too large"):
            await site.crawler().fetch_page("https://example.com/big", FAST)

    @pytest.mark.parametrize("status", [403, 404, 500, 503])
    async def test_error_status(self, site: Site, status: int) -> None:
        site.add("example.com", "/e", "x", status=status)
        with pytest.raises(FetchError, match=str(status)):
            await site.crawler().fetch_page("https://example.com/e", FAST)

    async def test_network_failure_is_a_fetch_error(self) -> None:
        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        client = httpx.AsyncClient(transport=httpx.MockTransport(boom))
        crawler = WebCrawler(UrlGuard(FakeResolver()), client)
        with pytest.raises(FetchError):
            await crawler.fetch_page("https://example.com/", FAST)

    async def test_unknown_host(self, site: Site) -> None:
        with pytest.raises(FetchError):
            await site.crawler().fetch_page("https://nx.example/", FAST)

    async def test_malformed_html_still_fetches(self, site: Site) -> None:
        site.add("example.com", "/bad", "<html><title>Hi<p><a href=>\x00\x01<<<>>")
        result = await site.crawler().fetch_page("https://example.com/bad", FAST)
        assert result.html


class TestRobots:
    async def test_disallowed_page_is_refused(self, site: Site) -> None:
        site.add("example.com", "/robots.txt", "User-agent: *\nDisallow: /private", "text/plain")
        site.add("example.com", "/private/x", page())
        with pytest.raises(FetchError, match="robots"):
            await site.crawler().fetch_page("https://example.com/private/x", FAST)
        assert ("example.com", "/private/x") not in site.requests

    async def test_specific_agent_rule(self, site: Site) -> None:
        site.add(
            "example.com",
            "/robots.txt",
            "User-agent: SourceLockedBot-Crawler\nDisallow: /\n",
            "text/plain",
        )
        site.add("example.com", "/", page())
        with pytest.raises(FetchError, match="robots"):
            await site.crawler().fetch_page("https://example.com/", FAST)

    async def test_unreachable_robots_means_no_fetching(self, site: Site) -> None:
        site.add("example.com", "/robots.txt", "boom", "text/plain", status=503)
        site.add("example.com", "/", page())
        with pytest.raises(FetchError, match="robots"):
            await site.crawler().fetch_page("https://example.com/", FAST)

    async def test_missing_robots_allows(self, site: Site) -> None:
        site.add("example.com", "/", page())
        assert (await site.crawler().fetch_page("https://example.com/", FAST)).url

    async def test_garbage_robots_is_harmless(self, site: Site) -> None:
        site.add("example.com", "/robots.txt", b"\xff\xfe\x00garbage<<>>", "text/plain")
        site.add("example.com", "/", page())
        assert (await site.crawler().fetch_page("https://example.com/", FAST)).url


class TestCrawl:
    async def test_follows_same_host_links_only(self, site: Site) -> None:
        site.add(
            "example.com",
            "/",
            page(
                "/a",
                "https://example.com/b",
                "https://other.com/x",
                "mailto:a@b.c",
                "#frag",
                "javascript:void(0)",
                "ftp://example.com/f",
            ),
        )
        site.add("example.com", "/a", page(text="A"))
        site.add("example.com", "/b", page(text="B"))
        site.add("other.com", "/x", page(text="OFF HOST"))
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        urls = {p.url for p in result.pages}
        assert urls == {"https://example.com/", "https://example.com/a", "https://example.com/b"}
        assert site.hosts_requested() == {"example.com"}

    async def test_subdomain_is_off_host(self, site: Site) -> None:
        site.add("example.com", "/", page("https://blog.example.com/p"))
        site.add("blog.example.com", "/p", page())
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 1

    async def test_max_depth(self, site: Site) -> None:
        site.add("example.com", "/", page("/1"))
        site.add("example.com", "/1", page("/2"))
        site.add("example.com", "/2", page("/3"))
        site.add("example.com", "/3", page())
        settings = CrawlSettings(delay_s=0, crawl=True, max_depth=2)
        result = await site.crawler().crawl("https://example.com/", settings)
        assert [p.url.rsplit("/", 1)[-1] for p in result.pages] == ["", "1", "2"]

    async def test_depth_zero_fetches_only_start(self, site: Site) -> None:
        site.add("example.com", "/", page("/1"))
        site.add("example.com", "/1", page())
        settings = CrawlSettings(delay_s=0, crawl=True, max_depth=0)
        result = await site.crawler().crawl("https://example.com/", settings)
        assert len(result.pages) == 1

    async def test_max_pages(self, site: Site) -> None:
        site.add("example.com", "/", page(*[f"/p{i}" for i in range(20)]))
        for i in range(20):
            site.add("example.com", f"/p{i}", page())
        settings = CrawlSettings(delay_s=0, crawl=True, max_pages=5)
        result = await site.crawler().crawl("https://example.com/", settings)
        assert len(result.pages) == 5

    async def test_cycles_and_duplicates_visited_once(self, site: Site) -> None:
        site.add("example.com", "/", page("/a", "/a#x", "/a/", "/"))
        site.add("example.com", "/a", page("/", "/a"))
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 2

    async def test_skips_binary_links_and_failed_pages(self, site: Site) -> None:
        site.add("example.com", "/", page("/doc.pdf", "/broken", "/ok", "/img.png"))
        site.add("example.com", "/broken", "x", status=500)
        site.add("example.com", "/ok", page())
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 2
        assert "https://example.com/broken" in result.skipped
        assert ("example.com", "/doc.pdf") not in site.requests

    async def test_robots_disallowed_links_skipped(self, site: Site) -> None:
        site.add("example.com", "/robots.txt", "User-agent: *\nDisallow: /admin", "text/plain")
        site.add("example.com", "/", page("/admin/x", "/ok"))
        site.add("example.com", "/ok", page())
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert "https://example.com/admin/x" in result.skipped
        assert ("example.com", "/admin/x") not in site.requests

    async def test_private_ip_links_are_never_followed(self, site: Site) -> None:
        site.add("example.com", "/", page("http://127.0.0.1/admin", "http://10.0.0.1/", "/ok"))
        site.add("example.com", "/ok", page())
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 2
        assert site.hosts_requested() == {"example.com"}

    async def test_internal_redirect_target_is_skipped(self, site: Site) -> None:
        site.add("example.com", "/", page("/jump"))
        site.add("example.com", "/jump", "", status=302, headers={"location": "http://evil.test/"})
        resolver = FakeResolver({"evil.test": ["10.0.0.1"]})
        result = await site.crawler(resolver).crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 1
        assert "https://example.com/jump" in result.skipped

    async def test_cross_host_redirect_is_not_kept(self, site: Site) -> None:
        site.add("example.com", "/", page("/jump"))
        site.add(
            "example.com", "/jump", "", status=302, headers={"location": "https://other.com/x"}
        )
        site.add("other.com", "/x", page(text="elsewhere"))
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert len(result.pages) == 1
        assert result.skipped["https://example.com/jump"] == "redirected to another host"

    async def test_start_page_failure_raises(self, site: Site) -> None:
        with pytest.raises(FetchError):
            await site.crawler().crawl("https://example.com/missing", CRAWL)

    async def test_crawl_start_blocked_by_robots(self, site: Site) -> None:
        site.add("example.com", "/robots.txt", "User-agent: *\nDisallow: /", "text/plain")
        with pytest.raises(FetchError, match="robots"):
            await site.crawler().crawl("https://example.com/", CRAWL)

    async def test_sitemap_adds_same_host_urls(self, site: Site) -> None:
        site.add("example.com", "/", page())
        site.add(
            "example.com",
            "/sitemap.xml",
            "<urlset><url><loc>https://example.com/s1</loc></url>"
            "<url><loc>https://other.com/off</loc></url>"
            "<url><loc>http://127.0.0.1/x</loc></url></urlset>",
            "application/xml",
        )
        site.add("example.com", "/s1", page(text="S1"))
        settings = CrawlSettings(delay_s=0, crawl=True, use_sitemap=True)
        result = await site.crawler().crawl("https://example.com/", settings)
        assert {p.url for p in result.pages} == {"https://example.com/", "https://example.com/s1"}

    async def test_sitemap_index(self, site: Site) -> None:
        site.add("example.com", "/", page())
        site.add(
            "example.com",
            "/robots.txt",
            "User-agent: *\nAllow: /\nSitemap: https://example.com/index.xml",
            "text/plain",
        )
        site.add(
            "example.com",
            "/index.xml",
            "<sitemapindex><sitemap><loc>https://example.com/child.xml</loc></sitemap>"
            "</sitemapindex>",
            "application/xml",
        )
        site.add(
            "example.com",
            "/child.xml",
            "<urlset><url><loc>https://example.com/c1</loc></url></urlset>",
            "application/xml",
        )
        site.add("example.com", "/c1", page())
        settings = CrawlSettings(delay_s=0, crawl=True, use_sitemap=True)
        result = await site.crawler().crawl("https://example.com/", settings)
        assert len(result.pages) == 2

    async def test_missing_sitemap_is_fine(self, site: Site) -> None:
        site.add("example.com", "/", page())
        settings = CrawlSettings(delay_s=0, crawl=True, use_sitemap=True)
        assert len((await site.crawler().crawl("https://example.com/", settings)).pages) == 1

    async def test_absurd_link_forms(self, site: Site) -> None:
        links = ["", "   ", "http://", "//", "https://exa mple.com/", "/" + "a" * 5000, "?q=1"]
        site.add("example.com", "/", page(*links))
        result = await site.crawler().crawl("https://example.com/", CRAWL)
        assert result.pages[0].url == "https://example.com/"
