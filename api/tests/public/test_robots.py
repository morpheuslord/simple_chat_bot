"""robots.txt: crawlers are told to stay out, and are never treated as abuse."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from tests.public.conftest import Harness

EXPECTED = "User-agent: *\nDisallow: /\n"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


class TestRobotsTxt:
    async def test_disallows_everything_as_cacheable_plain_text(self, harness: Harness) -> None:
        response = await harness.client.get("/robots.txt", headers=harness.headers())
        assert response.status_code == 200
        assert response.text == EXPECTED
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["cache-control"] == "public, max-age=86400"
        assert response.headers["content-length"] == str(len(EXPECTED))

    async def test_security_headers_still_apply(self, harness: Harness) -> None:
        response = await harness.client.get("/robots.txt")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "x-request-id" in response.headers
        assert "access-control-allow-origin" not in response.headers

    async def test_head_has_headers_and_no_body(self, harness: Harness) -> None:
        response = await harness.client.head("/robots.txt")
        assert response.status_code == 200
        assert response.content == b""
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["content-length"] == str(len(EXPECTED))
        assert response.headers["cache-control"] == "public, max-age=86400"

    async def test_crawler_is_not_scored_logged_or_banned(self, harness: Harness) -> None:
        headers = harness.headers() | {"user-agent": GOOGLEBOT}
        for _ in range(60):
            response = await harness.client.get("/robots.txt", headers=headers)
            assert response.status_code == 200
        assert await harness.score() == 0
        assert await harness.ban() is None
        assert await harness.security_rows() == []
        assert await harness.chat_rows() == []

    async def test_works_without_any_client_headers(self, harness: Harness) -> None:
        # No Cloudflare IP, no user agent: still answered, still not logged.
        response = await harness.client.get("/robots.txt", headers={"user-agent": ""})
        assert response.text == EXPECTED
        assert await harness.security_rows() == []

    @pytest.mark.parametrize("ip", ["", "garbage", "999.0.0.1", "1.2.3.4, 5.6.7.8", "::ffff:zz"])
    async def test_bad_client_ip_is_not_a_security_event(self, harness: Harness, ip: str) -> None:
        response = await harness.client.get("/robots.txt", headers={"cf-connecting-ip": ip})
        assert response.text == EXPECTED
        assert await harness.security_rows() == []

    async def test_banned_visitor_still_gets_it_and_nothing_is_logged(
        self, harness: Harness
    ) -> None:
        for _ in range(7):
            await harness.embed(referer="https://evil.example.net/")
        assert await harness.ban() is not None
        logged = len(await harness.security_rows())
        score = await harness.score()
        response = await harness.client.get("/robots.txt", headers=harness.headers())
        assert response.text == EXPECTED
        assert len(await harness.security_rows()) == logged
        assert await harness.score() == score

    @pytest.mark.parametrize(
        "host",
        [
            "evil.example.net",
            "localhost",
            "127.0.0.1:8000",
            "[::1]",
            "xn--bcher-kva.example",
            "a" * 200 + ".example",
            "",
        ],
    )
    async def test_any_host(self, harness: Harness, host: str) -> None:
        response = await harness.client.get("/robots.txt", headers=harness.headers(host=host))
        assert response.status_code == 200
        assert response.text == EXPECTED
        assert await harness.security_rows() == []

    async def test_query_string_is_ignored(self, harness: Harness) -> None:
        response = await harness.client.get("/robots.txt?x=%00&y=" + "a" * 5000)
        assert response.text == EXPECTED

    async def test_a_hit_on_the_embed_page_does_not_leak_into_robots(
        self, harness: Harness
    ) -> None:
        # The embed refusal is scored; the robots request next to it is not.
        await harness.embed(referer="https://evil.example.net/")
        before = await harness.score()
        await harness.client.get("/robots.txt", headers=harness.headers())
        assert await harness.score() == before
        assert len(await harness.security_rows()) == 1

    @pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
    async def test_other_methods_are_an_empty_404(self, harness: Harness, method: str) -> None:
        response = await harness.client.request(method, "/robots.txt", content=b"x")
        assert (response.status_code, response.content) == (404, b"")

    @pytest.mark.parametrize(
        "path",
        [
            "/ROBOTS.TXT",
            "/robots.txt.bak",
            "/robots",
            "//robots.txt",
            "/%72obots.txtx",
        ],
    )
    async def test_lookalike_paths_are_not_served(self, harness: Harness, path: str) -> None:
        response = await harness.client.get(path)
        assert (response.status_code, response.content) == (404, b"")

    async def test_trailing_slash_only_redirects_and_is_not_logged(self, harness: Harness) -> None:
        # The framework's own slash redirect; it never reaches the gateway either.
        response = await harness.client.get("/robots.txt/")
        assert response.status_code == 307
        assert response.headers["location"].endswith("/robots.txt")
        assert await harness.security_rows() == []
