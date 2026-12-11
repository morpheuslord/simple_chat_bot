"""Section-aware chunking, overlap, context lines and the optional model context.

Docling's HTML backend needs no models, and `WordCounter` stands in for the tokenizer,
so these run fast.
"""

from __future__ import annotations

from itertools import pairwise

import pytest
from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem
from scb_core.knowledge.models import ChunkDraft, ConvertedSource, SourceLocation
from scb_worker.processing import (
    ChunkingSettings,
    ContextRequest,
    ContextualRetrieval,
    ContextualRetrievalSettings,
    KnowledgeChunker,
    SourceConverter,
    SourceProcessor,
)
from scb_worker.processing.contextual import ChunkContextualizer
from worker_fakes import WordCounter

URL = "https://example.com/services/mssp.html"


def sentences(topic: str, count: int, words: int = 12) -> str:
    filler = " ".join(["word"] * (words - 4))
    return " ".join(f"{topic} sentence {i} {filler}." for i in range(count))


@pytest.fixture(scope="module")
def converter() -> SourceConverter:
    return SourceConverter()


@pytest.fixture
def counter() -> WordCounter:
    return WordCounter()


def chunker_for(counter: WordCounter, **settings: float) -> KnowledgeChunker:
    return KnowledgeChunker(counter=counter, settings=ChunkingSettings(**settings))


def html_doc(converter: SourceConverter, body: str) -> DoclingDocument:
    html = f'<html><head><meta charset="utf-8"><title>T</title></head><body>{body}</body></html>'
    return converter.convert_html(html.encode(), URL)


class TestSizingAndOverlap:
    def test_long_section_is_split_within_target_with_overlap(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        doc = html_doc(converter, f"<h1>Monitoring</h1><p>{sentences('Alpha', 80)}</p>")
        chunks = chunker_for(counter, target_tokens=100).chunk(doc, "Acme").chunks
        assert len(chunks) >= 8
        assert all(counter.count(c.text) <= 100 for c in chunks)
        for before, after in pairwise(chunks):
            first_sentence = after.text.split(".")[0]
            # Each chunk starts with words the previous one ended with.
            assert first_sentence in before.text
        # Overlap stays near 15% of the target, never the whole chunk.
        assert all(c.text != chunks[0].text for c in chunks[1:])

    def test_no_overlap_across_sections(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        body = (
            f"<h1>One</h1><p>{sentences('Alpha', 20)}</p><h1>Two</h1><p>{sentences('Beta', 20)}</p>"
        )
        chunks = chunker_for(counter, target_tokens=400).chunk(html_doc(converter, body)).chunks
        assert [c.headings for c in chunks] == [["One"], ["Two"]]
        assert "Alpha" not in chunks[1].text and "Beta" not in chunks[0].text

    def test_zero_overlap_setting(self, converter: SourceConverter, counter: WordCounter) -> None:
        doc = html_doc(converter, f"<h1>S</h1><p>{sentences('Alpha', 40)}</p>")
        chunks = chunker_for(counter, target_tokens=60, overlap_ratio=0).chunk(doc).chunks
        joined = " ".join(c.text for c in chunks)
        assert joined.count("Alpha sentence 5 ") == 1

    def test_a_giant_sentence_is_hard_split(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        doc = html_doc(converter, "<p>" + " ".join(f"w{i}" for i in range(1000)) + "</p>")
        chunks = chunker_for(counter, target_tokens=100).chunk(doc).chunks
        assert len(chunks) >= 10 and all(counter.count(c.text) <= 100 for c in chunks)
        assert "w999" in chunks[-1].text

    def test_target_is_capped_by_the_embedding_window(self, counter: WordCounter) -> None:
        chunker = KnowledgeChunker(max_tokens=64, counter=counter)
        doc = DoclingDocument(name="d")
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=sentences("Alpha", 30))
        chunks = chunker.chunk(doc).chunks
        assert all(counter.count(c.contextualized_text) <= 62 for c in chunks)


class TestSmallPiecesAndNoise:
    def test_tiny_sections_are_not_merged_across_headings(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        # Small chunks merge only inside the exact same heading path, so one flagged
        # line can never hold a sibling section's clean text.
        body = (
            "<h1>FAQ</h1>"
            "<h2>Opening hours</h2><p>We open at nine.</p>"
            "<h2>Weekends</h2><p>Closed on Sundays.</p>"
        )
        chunks = chunker_for(counter).chunk(html_doc(converter, body)).chunks
        assert [(c.headings, c.text) for c in chunks] == [
            (["FAQ", "Opening hours"], "We open at nine."),
            (["FAQ", "Weekends"], "Closed on Sundays."),
        ]

    def test_tiny_trailing_piece_is_merged(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        body = f"<h1>S</h1><p>{sentences('Alpha', 9)}</p><p>Short tail.</p>"
        chunks = chunker_for(counter, target_tokens=100).chunk(html_doc(converter, body)).chunks
        assert len(chunks) == 1 and chunks[0].text.endswith("Short tail.")

    def test_unrelated_sections_are_not_merged(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        body = (
            f"<h1>A</h1><h2>A1</h2><p>{sentences('Alpha', 10)}</p>"
            f"<h1>B</h1><h2>B1</h2><p>Tiny.</p><h2>B2</h2><p>{sentences('Beta', 10)}</p>"
        )
        chunks = chunker_for(counter).chunk(html_doc(converter, body)).chunks
        assert all("Alpha" not in c.text or "Tiny" not in c.text for c in chunks)

    def test_no_heading_only_chunks(self, converter: SourceConverter, counter: WordCounter) -> None:
        body = (
            f"<h1>Empty section</h1><h1>Full</h1><p>{sentences('Alpha', 10)}</p><h2>Dangling</h2>"
        )
        chunks = chunker_for(counter).chunk(html_doc(converter, body)).chunks
        assert chunks and all(c.text.strip() not in {"Empty section", "Dangling"} for c in chunks)

    def test_heading_only_document_still_keeps_its_words(self, counter: WordCounter) -> None:
        doc = DoclingDocument(name="scan")
        doc.add_heading(text="Opening hours", level=1)
        doc.add_heading(text="Monday to Friday", level=2)
        [chunk] = chunker_for(counter).chunk(doc).chunks
        assert "Opening hours" in chunk.text and "Monday to Friday" in chunk.text

    def test_link_lists_are_dropped(self, converter: SourceConverter, counter: WordCounter) -> None:
        menu = "".join(
            f'<li><a href="https://example.com/{p}">{p} services</a></li>'
            for p in ("mssp", "cyber", "cloud", "audit")
        )
        body = f"<h1>Services</h1><ul>{menu}</ul><p>{sentences('Alpha', 6)}</p>"
        chunks = chunker_for(counter).chunk(html_doc(converter, body)).chunks
        assert chunks and all("cyber services" not in c.text for c in chunks)

    def test_a_document_of_only_links_gives_no_chunks(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        body = '<p><a href="https://example.com/a">Read more</a></p>'
        assert chunker_for(counter).chunk(html_doc(converter, body)).chunks == []

    def test_inline_links_are_kept_on_the_chunk_as_plain_text(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        body = (
            f'<p>{sentences("Alpha", 4)} See <a href="https://example.com/pricing">our pricing</a>'
            " for details.</p>"
        )
        [chunk] = chunker_for(counter).chunk(html_doc(converter, body)).chunks
        assert "](" not in chunk.text and "**" not in chunk.text
        assert "See our pricing for details" in chunk.text
        assert [(link.url, link.text) for link in chunk.links] == [
            ("https://example.com/pricing", "our pricing")
        ]


class TestPictures:
    """A picture is not text: Docling's placeholder must never reach a chunk."""

    @staticmethod
    def assert_clean(chunks: list[ChunkDraft]) -> None:
        for chunk in chunks:
            assert chunk.text.strip()
            assert "<!--" not in chunk.text and "image -->" not in chunk.text
            assert "<!--" not in chunk.contextualized_text

    def test_picture_without_text_makes_no_chunk(self, counter: WordCounter) -> None:
        doc = DoclingDocument(name="shapes")
        doc.add_picture()
        assert chunker_for(counter).chunk(doc).chunks == []

    def test_picture_caption_is_kept_without_the_placeholder(self, counter: WordCounter) -> None:
        doc = DoclingDocument(name="chart")
        caption = doc.add_text(label=DocItemLabel.CAPTION, text="Sales rose in May.")
        doc.add_picture(caption=caption)
        chunks = chunker_for(counter).chunk(doc).chunks
        assert [c.text for c in chunks] == ["Sales rose in May."]
        self.assert_clean(chunks)

    def test_text_around_a_picture_stays_and_the_placeholder_goes(
        self, counter: WordCounter
    ) -> None:
        doc = DoclingDocument(name="page")
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=sentences("Alpha", 3))
        doc.add_picture()
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=sentences("Beta", 3))
        chunks = chunker_for(counter).chunk(doc).chunks
        assert chunks
        self.assert_clean(chunks)
        joined = " ".join(c.text for c in chunks)
        assert "Alpha" in joined and "Beta" in joined


class TestBareHeadings:
    """OCR often labels the only line of a scanned page a heading; that text must stay."""

    @staticmethod
    def on_page(page: int, text: str) -> ProvenanceItem:
        box = BoundingBox(l=10, t=10, r=200, b=40)
        return ProvenanceItem(page_no=page, bbox=box, charspan=(0, len(text)))

    def test_a_heading_ending_a_scanned_page_is_kept(self, counter: WordCounter) -> None:
        doc = DoclingDocument(name="mixed")
        body = sentences("Refunds", 3)
        doc.add_heading(text="Refunds", level=1, prov=self.on_page(1, "Refunds"))
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=body, prov=self.on_page(1, body))
        last = "Delivery takes three days"
        doc.add_heading(text=last, level=1, prov=self.on_page(2, last))
        chunks = chunker_for(counter).chunk(doc).chunks
        [kept] = [c for c in chunks if c.text == last]
        assert kept.location.page == 2
        assert any("Refunds" in c.text for c in chunks)

    def test_a_parent_heading_is_not_a_chunk_of_its_own(self, counter: WordCounter) -> None:
        doc = DoclingDocument(name="site")
        doc.add_heading(text="Services", level=1)
        doc.add_heading(text="Managed security", level=2)
        doc.add_text(label=DocItemLabel.PARAGRAPH, text=sentences("Detection", 3))
        chunks = chunker_for(counter).chunk(doc).chunks
        assert chunks and all(c.text.strip() != "Services" for c in chunks)


class TestContext:
    def test_context_line_has_title_section_and_url(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        doc = html_doc(converter, f"<h1>Services</h1><h2>MSSP</h2><p>{sentences('Alpha', 4)}</p>")
        [chunk] = chunker_for(counter).chunk(doc, "Acme security", URL).chunks
        assert chunk.context == "Acme security > Services > MSSP (example.com/services/mssp.html)"
        assert chunk.contextualized_text == f"{chunk.context}\n{chunk.text}"
        assert chunk.location.url == URL

    def test_title_repeated_as_heading_is_shown_once(self, counter: WordCounter) -> None:
        chunker = chunker_for(counter)
        chunk = ChunkDraft(ordinal=0, text="x", headings=["Guide", "Setup"])
        assert chunker.context_line(chunk, "Guide") == "Guide > Setup"

    @pytest.mark.parametrize(
        ("location", "where"),
        [
            (SourceLocation(page=7), "page 7"),
            (SourceLocation(sheet="Prices", row_start=2, row_end=9), "sheet Prices, rows 2-9"),
            (SourceLocation(sheet="Prices"), "sheet Prices"),
            (SourceLocation(), ""),
        ],
    )
    def test_where(self, counter: WordCounter, location: SourceLocation, where: str) -> None:
        chunk = ChunkDraft(ordinal=0, text="x", location=location)
        assert chunker_for(counter).context_line(chunk, None) == where

    def test_contextualized_text_always_fits_the_window(self, counter: WordCounter) -> None:
        chunker = KnowledgeChunker(max_tokens=512, counter=counter)
        chunk = ChunkDraft(
            ordinal=0,
            text=" ".join(["body"] * 505),
            headings=[" ".join(["heading"] * 60)] * 10,
        )
        chunker.contextualize(chunk, " ".join(["title"] * 300), extra=" ".join(["llm"] * 400))
        assert counter.count(chunk.contextualized_text) <= 510
        # The chunk's own words win over the context when space is short.
        assert chunk.contextualized_text.endswith("body")
        assert chunk.text == " ".join(["body"] * 505)

    def test_no_section_text_is_stored_so_held_siblings_cannot_leak(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        # Sections are built at question time from approved chunks only; a stored copy
        # would carry the text of siblings that screening later holds.
        body = f"<h1>S</h1><p>{sentences('Alpha', 20)}</p><h2>Sub</h2><p>{sentences('Beta', 3)}</p>"
        chunks = chunker_for(counter, target_tokens=100).chunk(html_doc(converter, body)).chunks
        assert len(chunks) > 1
        assert all(c.section_text is None for c in chunks)

    def test_spans_and_ordinals_line_up(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        doc = html_doc(converter, f"<h1>A</h1><p>{sentences('Alpha', 30)}</p>")
        result = chunker_for(counter, target_tokens=100).chunk(doc)
        assert len(result.spans) == len(result.chunks)
        assert [c.ordinal for c in result.chunks] == list(range(len(result.chunks)))


class FakeContextualizer(ChunkContextualizer):
    def __init__(self, answer: str = "This chunk is about pricing.", fail: bool = False) -> None:
        self.requests: list[ContextRequest] = []
        self.answer = answer
        self.fail = fail

    async def situate(self, request: ContextRequest) -> str:
        self.requests.append(request)
        if self.fail:
            raise RuntimeError("model down")
        return self.answer


def source(count: int, words: int = 100) -> ConvertedSource:
    chunks = [
        ChunkDraft(ordinal=i, text=" ".join([f"w{i}"] * words), headings=["H"])
        for i in range(count)
    ]
    return ConvertedSource(chunks=chunks, title="Doc")


class TestContextualRetrieval:
    async def test_off_by_default_and_makes_no_calls(self, counter: WordCounter) -> None:
        fake = FakeContextualizer()
        step = ContextualRetrieval(chunker_for(counter), fake)
        assert not step.active
        assert await step.apply(source(2)) == 0 and fake.requests == []

    async def test_enabled_without_a_model_does_nothing(self, counter: WordCounter) -> None:
        step = ContextualRetrieval(
            chunker_for(counter), None, ContextualRetrievalSettings(enabled=True)
        )
        assert await step.apply(source(1)) == 0

    async def test_adds_the_sentence_to_the_embedded_text(self, counter: WordCounter) -> None:
        fake = FakeContextualizer()
        result = source(2)
        step = ContextualRetrieval(
            chunker_for(counter), fake, ContextualRetrievalSettings(enabled=True)
        )
        assert await step.apply(result) == 2
        chunk = result.chunks[0]
        assert "This chunk is about pricing." in chunk.context
        assert chunk.contextualized_text.startswith("Doc > H\nThis chunk is about pricing.")
        assert "<chunk>" in fake.requests[0].prompt() and "Doc" in fake.requests[0].prompt()

    async def test_caps_and_short_chunks(self, counter: WordCounter) -> None:
        fake = FakeContextualizer()
        result = source(5)
        result.chunks.append(ChunkDraft(ordinal=5, text="too short"))
        settings = ContextualRetrievalSettings(enabled=True, max_chunks=3)
        assert await ContextualRetrieval(chunker_for(counter), fake, settings).apply(result) == 3
        assert len(fake.requests) == 3

    async def test_token_budget_stops_the_step(self, counter: WordCounter) -> None:
        fake = FakeContextualizer()
        result = source(10)
        settings = ContextualRetrievalSettings(enabled=True, max_input_tokens=3000)
        done = await ContextualRetrieval(chunker_for(counter), fake, settings).apply(result)
        assert 0 < done < 10
        assert any("token cap" in w for w in result.warnings)

    async def test_model_failure_keeps_the_plain_context(self, counter: WordCounter) -> None:
        result = source(1)
        chunker = chunker_for(counter)
        chunker.contextualize(result.chunks[0], "Doc")
        before = result.chunks[0].contextualized_text
        step = ContextualRetrieval(
            chunker, FakeContextualizer(fail=True), ContextualRetrievalSettings(enabled=True)
        )
        assert await step.apply(result) == 0
        assert result.chunks[0].contextualized_text == before

    async def test_hostile_answer_is_flattened_and_capped(self, counter: WordCounter) -> None:
        fake = FakeContextualizer(answer="line one\n\n\nline two " + "x" * 5000)
        result = source(1)
        settings = ContextualRetrievalSettings(enabled=True, max_context_chars=50)
        await ContextualRetrieval(chunker_for(counter), fake, settings).apply(result)
        extra = result.chunks[0].context.split("\n")[1]
        assert extra.startswith("line one line two") and len(extra) <= 50

    async def test_flagged_chunks_get_no_call_and_never_reach_a_prompt(
        self, counter: WordCounter
    ) -> None:
        fake = FakeContextualizer()
        result = source(3)
        result.chunks[1].screen_reasons = ["aws access key"]
        step = ContextualRetrieval(
            chunker_for(counter), fake, ContextualRetrievalSettings(enabled=True)
        )
        assert await step.apply(result) == 2
        assert [r.chunk for r in fake.requests] == [result.chunks[0].text, result.chunks[2].text]
        assert all("w1" not in r.prompt() for r in fake.requests)
        assert "\n" not in result.chunks[1].context  # the held chunk kept its plain context

    async def test_a_context_that_trips_the_scanner_flags_its_chunk(
        self, counter: WordCounter
    ) -> None:
        fake = FakeContextualizer(answer=f"Uses the key AKIA{'B' * 16} for uploads.")
        result = source(2)
        step = ContextualRetrieval(
            chunker_for(counter), fake, ContextualRetrievalSettings(enabled=True)
        )
        assert await step.apply(result) == 2
        assert all(c.flagged for c in result.chunks)

    async def test_bot_patterns_also_screen_the_context(self, counter: WordCounter) -> None:
        settings = ContextualRetrievalSettings(enabled=True)
        result = source(1)
        fake = FakeContextualizer(answer="Covers the Project Falcon roadmap.")
        await ContextualRetrieval(chunker_for(counter), fake, settings).apply(result, [])
        assert not result.chunks[0].flagged
        result = source(1)
        await ContextualRetrieval(chunker_for(counter), fake, settings).apply(
            result, ["project falcon"]
        )
        assert result.chunks[0].flagged

    async def test_document_is_the_clean_section_else_the_page(self, counter: WordCounter) -> None:
        fake = FakeContextualizer()
        result = source(3)
        result.chunks[2].headings = ["Other"]
        step = ContextualRetrieval(
            chunker_for(counter), fake, ContextualRetrievalSettings(enabled=True)
        )
        await step.apply(result)
        first, _, alone = fake.requests
        assert "w0" in first.document and "w1" in first.document and "w2" not in first.document
        # A section of one chunk says nothing more, so the page is used instead.
        assert all(f"w{i}" in alone.document for i in range(3))


class TestProcessorRunsModelContextAfterScreening:
    async def test_held_chunks_are_screened_first_and_kept_out_of_prompts(
        self, converter: SourceConverter, counter: WordCounter
    ) -> None:
        fake = FakeContextualizer()
        chunker = chunker_for(counter)
        step = ContextualRetrieval(chunker, fake, ContextualRetrievalSettings(enabled=True))
        processor = SourceProcessor(converter=converter, chunker=chunker, contextual=step)
        result = source(2)
        result.chunks[1].text = f"Deploy key AKIA{'C' * 16} here. " + result.chunks[1].text
        out = await processor._finish(result, [], None)
        assert out.chunks[1].flagged and not out.chunks[0].flagged
        assert len(fake.requests) == 1
        assert "AKIA" not in fake.requests[0].prompt()
