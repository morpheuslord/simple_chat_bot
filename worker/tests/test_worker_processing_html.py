"""Web pages and HTML files end to end, without models (Docling's HTML path needs none)."""

from __future__ import annotations

import json

import pytest
from scb_core.knowledge.models import ConvertedSource
from scb_worker.processing import (
    CrawlSettings,
    KnowledgeChunker,
    SourceConverter,
    SourceProcessor,
)
from scb_worker.processing.errors import EmptySourceError
from worker_fakes import FakeResolver, Site, WordCounter
from worker_samples import SampleFiles

CRAWL = CrawlSettings(delay_s=0, crawl=True, max_depth=1)
MENU = (
    '<header class="site-header"><nav><ul>'
    '<li><a href="../mssp.html">Managed security (MSSP)</a></li>'
    '<li><a href="../services/cyber.html">Cybersecurity</a></li>'
    "</ul></nav></header>"
)
FOOTER = (
    '<div class="cta"><p>Ready to secure your business? Book a call with our team today.</p></div>'
    "<footer><p>© 2025 Acme Ltd</p></footer>"
    '<div id="cookie-banner">We use cookies to improve the site.</div>'
)
FAQ = {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    "mainEntity": [
        {
            "@type": "Question",
            "name": "Do you work weekends?",
            "acceptedAnswer": {"@type": "Answer", "text": "<p>Yes, <b>all weekend</b>.</p>"},
        },
        {
            "@type": "Question",
            "name": "Already on the page?",
            "acceptedAnswer": {
                "@type": "Answer",
                "text": "Analysts watch around the clock and call you.",
            },
        },
    ],
}


def site_page(title: str, body: str, head: str = "") -> str:
    return (
        f"<html><head><title>{title}</title>"
        f'<meta name="description" content="About {title}">{head}</head>'
        f'<body><a class="skip-link" href="#main">Skip to content</a>{MENU}'
        f"<main>{body}</main>{FOOTER}</body></html>"
    )


def topic(name: str) -> str:
    return (
        f"<h1>{name}</h1><h2>Why the hours matter</h2>"
        f"<ul><li><strong>Coverage for {name}</strong><span>What happens outside nine to six"
        f"</span></li></ul>"
        + "".join(
            f"<p>{name} detail {i}: analysts watch around the clock and call you. "
            f'See <a href="/pricing">pricing for {name}</a> and '
            '<a href="../contact">contact</a>.</p>'
            for i in range(3)
        )
    )


@pytest.fixture(scope="module")
def converter() -> SourceConverter:
    return SourceConverter()


def processor_for(site: Site, converter: SourceConverter) -> SourceProcessor:
    return SourceProcessor(
        converter=converter,
        chunker=KnowledgeChunker(counter=WordCounter()),
        crawler=site.crawler(FakeResolver()),
    )


def crawl_site() -> Site:
    site = Site()
    site.add("example.com", "/robots.txt", "", "text/plain", status=404)
    links = "".join(f'<a href="/services/{n}.html">{n}</a>' for n in ("mssp", "soc", "cloud"))
    faq = f'<script type="application/ld+json">{json.dumps(FAQ)}</script>'
    site.add("example.com", "/", site_page("Home", f"<p>Welcome to Acme security.</p>{links}"))
    for name in ("mssp", "soc", "cloud"):
        site.add(
            "example.com",
            f"/services/{name}.html",
            site_page(name.upper(), topic(name.upper()), faq if name == "soc" else ""),
        )
    return site


def all_text(result: ConvertedSource) -> str:
    return "\n".join(c.text for c in result.chunks)


class TestCrawl:
    @pytest.fixture
    async def result(self, converter: SourceConverter) -> ConvertedSource:
        return await processor_for(crawl_site(), converter).process_url(
            "https://example.com/", CRAWL
        )

    async def test_menus_footers_banners_and_ctas_are_not_chunks(
        self, result: ConvertedSource
    ) -> None:
        text = all_text(result)
        assert "analysts watch around the clock" in text
        for junk in (
            "Managed security (MSSP)",
            "Cybersecurity",
            "Skip to content",
            "Ready to secure",
            "Acme Ltd",
            "cookies",
        ):
            assert junk not in text, junk

    async def test_words_are_not_glued(self, result: ConvertedSource) -> None:
        text = all_text(result)
        assert "for MSSP What happens" in text
        assert "**" not in text and "](" not in text

    async def test_links_are_absolute_on_chunks_and_pages(self, result: ConvertedSource) -> None:
        chunk_links = {link.url for c in result.chunks for link in c.links}
        assert "https://example.com/pricing" in chunk_links
        assert "https://example.com/contact" in chunk_links
        page = next(p for p in result.pages if p.url.endswith("/services/mssp.html"))
        # The raw menu is kept as link data even though it is not a chunk.
        assert ("https://example.com/mssp.html", "Managed security (MSSP)") in {
            (link.url, link.text) for link in page.links
        }

    async def test_page_metadata(self, result: ConvertedSource) -> None:
        assert result.title == "Home" and result.description == "About Home"
        assert {p.url for p in result.pages} == {
            "https://example.com/",
            "https://example.com/services/mssp.html",
            "https://example.com/services/soc.html",
            "https://example.com/services/cloud.html",
        }
        assert any(item.get("@type") == "FAQPage" for item in result.json_ld)
        assert result.source_meta()["pages"][0]["title"] == "Home"

    async def test_faq_json_ld_becomes_chunks_unless_already_on_the_page(
        self, result: ConvertedSource
    ) -> None:
        faq = [c for c in result.chunks if c.text.startswith("Q: ")]
        assert [c.text for c in faq] == ["Q: Do you work weekends?\nA: Yes, all weekend ."]
        assert faq[0].location.url == "https://example.com/services/soc.html"

    async def test_context_lines_and_ordinals(self, result: ConvertedSource) -> None:
        assert [c.ordinal for c in result.chunks] == list(range(len(result.chunks)))
        mssp = next(c for c in result.chunks if "MSSP detail" in c.text)
        assert mssp.context.startswith("MSSP > Why the hours matter (example.com/services/mssp")
        assert mssp.contextualized_text.endswith(mssp.text)

    async def test_two_pages_are_not_enough_for_repeat_removal(
        self, converter: SourceConverter
    ) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        shared = "<p>This paragraph appears on both pages of the site.</p>"
        site.add("example.com", "/", site_page("A", f'{shared}<a href="/b">b</a>'))
        site.add("example.com", "/b", site_page("B", shared))
        result = await processor_for(site, converter).process_url("https://example.com/", CRAWL)
        assert all_text(result).count("appears on both pages") == 2


class TestSinglePages:
    async def test_legacy_charset_page(self, converter: SourceConverter) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        body = site_page("Café", "<p>Le café crème coûte trois euros.</p>").encode("cp1252")
        site.add("example.com", "/", body, "text/html; charset=ISO-8859-1")
        result = await processor_for(site, converter).process_url(
            "https://example.com/", CrawlSettings(delay_s=0)
        )
        assert "Le café crème coûte trois euros." in all_text(result)
        assert result.title == "Café"

    async def test_page_of_only_menus_and_scripts_is_empty(
        self, converter: SourceConverter
    ) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        site.add("example.com", "/", f"<html><body>{MENU}<script>app()</script></body></html>")
        with pytest.raises(EmptySourceError):
            await processor_for(site, converter).process_url(
                "https://example.com/", CrawlSettings(delay_s=0)
            )

    async def test_html_file_upload_is_cleaned_too(self, converter: SourceConverter) -> None:
        html = site_page("Support", "<h1>Help</h1><p>Our support team answers within one day.</p>")
        result = await processor_for(Site(), converter).process_file(
            "page.html", html.encode("utf-8")
        )
        assert "answers within one day" in all_text(result)
        assert "Cybersecurity" not in all_text(result)
        assert result.title == "Support" and result.description == "About Support"

    async def test_sample_html_file(self, converter: SourceConverter) -> None:
        result = await processor_for(Site(), converter).process_file(
            "page.html", SampleFiles().html()
        )
        assert "support team answers within one day" in all_text(result)
        assert result.chunks[0].location.url is None


class TestTabularContext:
    async def test_rows_get_a_context_line(self, converter: SourceConverter) -> None:
        result = await processor_for(Site(), converter).process_file(
            "people.csv", SampleFiles().csv()
        )
        chunk = result.chunks[0]
        assert chunk.context.startswith("people.csv")
        assert "rows 2-4" in chunk.context
        assert chunk.contextualized_text.endswith(chunk.text)
