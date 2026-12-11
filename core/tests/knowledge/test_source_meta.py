"""`ConvertedSource.source_meta()` stays small however big the crawl is."""

from __future__ import annotations

import json

from scb_core.knowledge.models import ConvertedSource, LinkRef, PageMeta


def crawl(pages: int, *, title_chars: int = 50) -> ConvertedSource:
    metas = [
        PageMeta(
            url=f"https://acme.test/p{i}",
            canonical=f"https://acme.test/p{i}",
            title="T" * title_chars,
            description="D" * 300,
            json_ld=[{"@type": "Thing", "name": "x" * 100_000} for _ in range(20)],
            links=[LinkRef(url=f"https://acme.test/l{n}", text="link") for n in range(300)],
        )
        for i in range(pages)
    ]
    return ConvertedSource(description="Acme", pages=metas, json_ld=[m.json_ld[0] for m in metas])


class TestSourceMeta:
    def test_no_json_ld_or_links_in_meta(self) -> None:
        meta = crawl(3).source_meta()
        assert "json_ld" not in meta
        for page in meta["pages"]:
            assert set(page) <= {"url", "canonical", "title", "description", "extraction"}

    def test_300_page_crawl_stays_under_the_cap(self) -> None:
        meta = crawl(300).source_meta()
        assert len(json.dumps(meta)) <= ConvertedSource.META_MAX_BYTES

    def test_oversized_page_list_is_truncated_with_a_count(self) -> None:
        meta = crawl(300, title_chars=5000).source_meta()
        assert len(json.dumps(meta)) <= ConvertedSource.META_MAX_BYTES
        assert 0 < len(meta["pages"]) < 300
        assert meta["pages_total"] == 300

    def test_small_crawl_is_untouched(self) -> None:
        meta = crawl(2).source_meta()
        assert len(meta["pages"]) == 2 and "pages_total" not in meta

    def test_source_object_still_carries_json_ld_for_the_graph(self) -> None:
        source = crawl(2)
        source.source_meta()
        assert len(source.pages[0].json_ld) == 20 and source.pages[0].links
