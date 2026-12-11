"""Web page clean-up: charset, boilerplate, links, whitespace, metadata, repeated blocks."""

from __future__ import annotations

import pytest
from scb_worker.processing import (
    CharsetDetector,
    CrawlSettings,
    HtmlExtractor,
    HtmlSettings,
    RepeatedBlockFilter,
)
from worker_fakes import FakeResolver, Site

URL = "https://example.com/services/mssp.html"
LONG = "Our analysts watch your network day and night and call you when it matters. " * 4


def page(body: str, head: str = "<title>Managed security</title>") -> str:
    return f"<html><head>{head}</head><body>{body}</body></html>"


def text_of(html: str) -> str:
    from bs4 import BeautifulSoup

    return " ".join(BeautifulSoup(html, "lxml").get_text(" ").split())


@pytest.fixture
def extractor() -> HtmlExtractor:
    return HtmlExtractor()


class TestCharsetDetector:
    detector = CharsetDetector()

    def test_http_charset_wins(self) -> None:
        body = "Café crème".encode("cp1252")
        assert self.detector.detect(body, "text/html; charset=windows-1252") == "cp1252"
        assert self.detector.decode(body, "text/html; charset=windows-1252") == "Café crème"

    def test_meta_charset_is_used_without_a_header(self) -> None:
        body = '<meta charset="iso-8859-2"><p>Zażółć</p>'.encode("iso-8859-2")
        assert "Zażółć" in self.detector.decode(body, "text/html")

    def test_http_equiv_meta(self) -> None:
        body = (
            '<meta http-equiv="Content-Type" content="text/html; charset=koi8-r"><p>Привет</p>'
        ).encode("koi8-r")
        assert "Привет" in self.detector.decode(body)

    def test_utf8_beats_a_wrong_latin1_header(self) -> None:
        body = "Straße – naïve".encode()
        assert self.detector.detect(body, "text/html; charset=ISO-8859-1") == "utf-8"
        assert self.detector.decode(body, "text/html; charset=ISO-8859-1") == "Straße – naïve"

    def test_bom(self) -> None:
        body = "﻿Hello".encode("utf-8-sig")
        assert self.detector.decode(body) == "Hello"
        assert self.detector.decode("Hi".encode("utf-16")) == "Hi"

    def test_no_declaration_valid_utf8(self) -> None:
        assert self.detector.detect("日本語のテキスト".encode()) == "utf-8"

    def test_no_declaration_legacy_bytes_are_detected(self) -> None:
        body = ("Le café est très bon et la crème brûlée aussi. " * 20).encode("cp1252")
        decoded = self.detector.decode(body)
        assert "café" in decoded and "�" not in decoded

    @pytest.mark.parametrize(
        "header",
        ["text/html; charset=nonsense-9", "text/html; charset=", "text/html; charset=utf-16"],
    )
    def test_bogus_declarations_do_not_break_decoding(self, header: str) -> None:
        assert self.detector.decode(b"<p>plain ascii</p>", header) == "<p>plain ascii</p>"

    def test_undecodable_bytes_never_raise(self) -> None:
        body = b"\xff\xfe\xfa\x00\x81 broken"
        assert isinstance(self.detector.decode(body, "text/html; charset=utf-8"), str)

    async def test_crawler_records_the_encoding(self) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        body = "<html><head><title>Crème</title></head><body>Crème</body></html>"
        site.add("example.com", "/", body.encode("cp1252"), "text/html; charset=windows-1252")
        fetched = await site.crawler(FakeResolver()).fetch_page(
            "https://example.com/", CrawlSettings(delay_s=0)
        )
        assert fetched.encoding == "cp1252"
        assert fetched.title == "Crème"
        assert "Crème" in fetched.text()


class TestBoilerplate:
    def test_nav_header_footer_aside_and_menus_are_removed(self, extractor: HtmlExtractor) -> None:
        html = page(
            '<header class="site-header"><a href="/">Acme</a></header>'
            '<nav><ul><li><a href="../mssp.html">Managed security (MSSP)</a></li>'
            '<li><a href="../services/cyber.html">Cybersecurity</a></li></ul></nav>'
            '<div class="mega-menu">Products Solutions</div>'
            '<div role="navigation">Breadcrumb trail</div>'
            "<aside>Related offers</aside>"
            f"<p>{LONG}</p>"
            '<footer role="contentinfo">© 2025 Acme. All rights reserved.</footer>'
        )
        out = text_of(extractor.extract(html, URL).html)
        assert "analysts watch your network" in out
        for junk in (
            "Managed security (MSSP)",
            "Cybersecurity",
            "Products",
            "Breadcrumb",
            "Related offers",
            "All rights reserved",
            "Acme",
        ):
            assert junk not in out

    def test_cookie_banners_skip_links_scripts_forms_and_hidden(
        self, extractor: HtmlExtractor
    ) -> None:
        html = page(
            '<a class="skip-link" href="#main">Skip to content</a>'
            '<div id="cookie-consent">We use cookies <button>Accept</button></div>'
            '<div class="cky-consent-container">Consent manager</div>'
            "<script>var secret = 1;</script><style>.x{}</style><noscript>Enable JS</noscript>"
            '<form action="/search"><input name="q"><label>Search</label></form>'
            '<div hidden>Hidden text</div><div style="display: none">Invisible</div>'
            '<span aria-hidden="true">Icon</span>'
            f"<p>{LONG}</p>"
        )
        out = text_of(extractor.extract(html, URL).html)
        assert "analysts watch" in out
        for junk in (
            "Skip to content",
            "cookies",
            "Consent manager",
            "secret",
            "Enable JS",
            "Search",
            "Hidden text",
            "Invisible",
            "Icon",
        ):
            assert junk not in out

    def test_main_is_preferred(self, extractor: HtmlExtractor) -> None:
        html = page(f"<div><p>Sidebar promo text here</p></div><main><p>{LONG}</p></main>")
        result = extractor.extract(html, URL)
        assert result.meta.extraction == "main"
        assert "Sidebar promo" not in text_of(result.html)

    def test_single_article_is_preferred_and_keeps_its_header(
        self, extractor: HtmlExtractor
    ) -> None:
        html = page(
            "<div>Unrelated teaser</div>"
            f"<article><header><h1>Why the hours matter</h1></header><p>{LONG}</p></article>"
        )
        result = extractor.extract(html, URL)
        out = text_of(result.html)
        assert result.meta.extraction == "article"
        assert "Why the hours matter" in out and "Unrelated teaser" not in out

    def test_tiny_main_is_ignored_for_the_body(self, extractor: HtmlExtractor) -> None:
        html = page(f"<main><p>Hi</p></main><div><p>{LONG}</p></div>")
        result = extractor.extract(html, URL)
        assert result.meta.extraction == "body"
        assert "analysts watch" in text_of(result.html)

    def test_over_eager_cleaning_falls_back_to_the_whole_body(
        self, extractor: HtmlExtractor
    ) -> None:
        # Everything sits in an element that looks like a sidebar.
        html = page(f'<div class="sidebar"><p>{LONG}</p></div>')
        result = extractor.extract(html, URL)
        assert result.fallback
        assert "analysts watch" in text_of(result.html)

    def test_short_page_without_main_is_not_a_fallback(self, extractor: HtmlExtractor) -> None:
        result = extractor.extract(page("<h1>Help</h1><p>We answer within a day.</p>"), URL)
        assert not result.fallback and "within a day" in text_of(result.html)

    def test_page_wide_aspnet_form_is_kept(self, extractor: HtmlExtractor) -> None:
        html = page(f'<form id="aspnetForm"><div><p>{LONG}</p></div></form>')
        assert "analysts watch" in text_of(extractor.extract(html, URL).html)

    def test_content_class_names_are_not_mistaken_for_boilerplate(
        self, extractor: HtmlExtractor
    ) -> None:
        html = page(
            f'<div class="header-image"><p>{LONG}</p></div><div class="card-footer">Price 9</div>'
        )
        out = text_of(extractor.extract(html, URL).html)
        assert "analysts watch" in out and "Price 9" in out


class TestLinksAndWhitespace:
    def test_relative_links_become_absolute(self, extractor: HtmlExtractor) -> None:
        html = page(
            f'<main><p>{LONG} See <a href="../pricing.html#plans">pricing</a>, '
            '<a href="mailto:a@example.com">mail us</a> or <a href="javascript:void(0)">x</a>.'
            "</p></main>"
        )
        result = extractor.extract(html, URL)
        assert 'href="https://example.com/pricing.html"' in result.html
        assert "mailto:" not in result.html and "javascript:" not in result.html
        assert "mail us" in text_of(result.html)

    def test_base_href_is_respected(self, extractor: HtmlExtractor) -> None:
        html = page(
            f'<main><p>{LONG}<a href="docs/a">a</a></p></main>',
            head='<base href="https://cdn.example.com/root/"><title>T</title>',
        )
        assert 'href="https://cdn.example.com/root/docs/a"' in extractor.extract(html, URL).html

    def test_page_links_keep_the_menu_with_anchor_text(self, extractor: HtmlExtractor) -> None:
        html = page(
            '<nav><a href="../mssp.html">Managed security (MSSP)</a>'
            '<a href="../mssp.html">Duplicate</a><a href="#top">Top</a>'
            '<a href="ftp://x/y">ftp</a></nav>'
            f"<p>{LONG}</p>"
        )
        links = extractor.extract(html, URL).meta.links
        assert [(link.url, link.text) for link in links] == [
            ("https://example.com/mssp.html", "Managed security (MSSP)")
        ]

    def test_link_count_is_capped(self) -> None:
        many = "".join(f'<a href="/p{i}">p{i}</a>' for i in range(50))
        extractor = HtmlExtractor(HtmlSettings(max_links_per_page=10))
        assert len(extractor.extract(page(many), URL).meta.links) == 10

    def test_glued_inline_elements_get_a_space(self, extractor: HtmlExtractor) -> None:
        html = page(
            "<main><ul><li><strong>Why the hours matter</strong>"
            "<span>What happens outside nine to six</span></li></ul>"
            f"<div>First block</div><div>Second block</div><p>{LONG}</p></main>"
        )
        out = text_of(extractor.extract(html, URL).html)
        assert "matter What happens" in out
        assert "block Second" in out

    def test_real_word_splits_are_left_alone(self, extractor: HtmlExtractor) -> None:
        html = page(f"<main><p><b>W</b>ord and <em>re</em>use. {LONG}</p></main>")
        out = extractor.extract(html, URL).html
        assert "<b>W</b>ord and <em>re</em>use." in out


class TestMetadata:
    def test_title_description_canonical_and_json_ld(self, extractor: HtmlExtractor) -> None:
        head = (
            "<title> Managed   security | Acme </title>"
            '<meta name="description" content="24/7 monitoring for small firms">'
            '<link rel="canonical" href="/services/mssp">'
            '<script type="application/ld+json">{"@context": "https://schema.org", '
            '"@graph": [{"@type": "Organization", "name": "Acme"}, {"@type": "Service"}]}'
            "</script>"
            '<script type="application/ld+json">{not json</script>'
        )
        meta = extractor.extract(page(f"<p>{LONG}</p>", head), URL).meta
        assert meta.title == "Managed security | Acme"
        assert meta.description == "24/7 monitoring for small firms"
        assert meta.canonical == "https://example.com/services/mssp"
        assert [item["@type"] for item in meta.json_ld] == ["Organization", "Service"]

    def test_title_falls_back_to_og_title_then_h1(self, extractor: HtmlExtractor) -> None:
        og = '<meta property="og:title" content="From OG">'
        assert extractor.extract(page("<p>x</p>", og), URL).meta.title == "From OG"
        assert extractor.extract(page("<h1>Heading</h1>", ""), URL).meta.title == "Heading"
        assert extractor.extract(page("", ""), URL).meta.title is None

    def test_oversized_and_nul_json_ld_is_dropped(self) -> None:
        extractor = HtmlExtractor(HtmlSettings(max_json_ld_bytes=100))
        big = '{"@type": "Thing", "name": "' + "x" * 200 + '"}'
        nul = '{"@type": "Thing", "name": "a\\u0000b"}'
        head = (
            f'<script type="application/ld+json">{big}</script>'
            f'<script type="application/ld+json">{nul}</script>'
        )
        assert extractor.extract(page("<p>x</p>", head), URL).meta.json_ld == []


class TestHostileInput:
    @pytest.mark.parametrize(
        "html",
        [
            "",
            "plain text, no tags",
            "<html><body>" + "<div>" * 3000 + "deep" + "</div>" * 3000 + "</body></html>",
            "<p>unclosed <b>bold <i>italic",
            "<html>\x00<body>nul\x00byte</body></html>",
            '<a href="http://[::1">broken ipv6</a>',
        ],
    )
    def test_never_raises(self, extractor: HtmlExtractor, html: str) -> None:
        result = extractor.extract(html, URL)
        assert "\x00" not in result.html
        assert result.html.startswith("<html>")

    def test_absurd_nesting_keeps_the_words(self, extractor: HtmlExtractor) -> None:
        html = (
            "<html><head><title>Deep</title><script>bad()</script></head><body>"
            + "<div>" * 3000
            + "deep words"
            + "</div>" * 3000
            + "</body></html>"
        )
        result = extractor.extract(html, URL)
        assert result.fallback and result.meta.title == "Deep"
        assert "deep words" in result.html and "bad()" not in result.html

    def test_title_is_escaped(self, extractor: HtmlExtractor) -> None:
        html = page("<p>x</p>", "<title>&lt;script&gt;alert(1)&lt;/script&gt;</title>")
        assert "<script>" not in extractor.extract(html, URL).html


class TestRepeatedBlocks:
    def pages(self, n: int) -> list[str]:
        footer = "<p>Call us today for a free consultation.</p><p>© 2025 Acme</p>"
        return [
            page(
                f"<h1>Page {i}</h1><p>Unique text number {i} about topic {i}.</p>{footer}".replace(
                    "2025", str(2020 + i)
                )
            )
            for i in range(n)
        ]

    def test_blocks_on_most_pages_are_dropped(self) -> None:
        blocks = RepeatedBlockFilter()
        htmls = self.pages(5)
        repeated = blocks.repeated(blocks.fingerprints(h) for h in htmls)
        stripped = text_of(blocks.strip(htmls[0], repeated))
        assert "Unique text number 0" in stripped and "Page 0" in stripped
        assert "free consultation" not in stripped
        assert "Acme" not in stripped  # years differ, the block is still the same

    def test_needs_at_least_three_pages(self) -> None:
        blocks = RepeatedBlockFilter()
        htmls = self.pages(2)
        assert blocks.repeated(blocks.fingerprints(h) for h in htmls) == set()

    def test_needs_the_share_of_pages(self) -> None:
        blocks = RepeatedBlockFilter(HtmlSettings(repeat_min_ratio=0.5))
        shared = page("<p>Seen on three pages only.</p>")
        others = [page(f"<p>Other page {i}</p>") for i in range(4)]
        sets = [blocks.fingerprints(h) for h in [shared] * 3 + others]
        assert blocks.repeated(sets) == set()  # 3 of 7 is under half
        assert blocks.repeated(sets[:5]) != set()  # 3 of 5 is over half

    def test_prices_are_not_merged_by_the_fingerprint(self) -> None:
        assert RepeatedBlockFilter.fingerprint("Price: 99") != RepeatedBlockFilter.fingerprint(
            "Price: 199"
        )
        assert RepeatedBlockFilter.fingerprint("© 2024 Acme") == RepeatedBlockFilter.fingerprint(
            "©  2025   ACME"
        )
        assert RepeatedBlockFilter.fingerprint("   ") == ""

    def test_empty_lists_left_behind_are_removed(self) -> None:
        blocks = RepeatedBlockFilter()
        menu = "<ul><li>Home</li><li>About</li></ul>"
        htmls = [page(f"{menu}<p>Body {i}</p>") for i in range(3)]
        repeated = blocks.repeated(blocks.fingerprints(h) for h in htmls)
        assert "<ul" not in blocks.strip(htmls[0], repeated)

    def test_nothing_repeated_returns_the_same_html(self) -> None:
        assert RepeatedBlockFilter().strip("<p>x</p>", set()) == "<p>x</p>"
