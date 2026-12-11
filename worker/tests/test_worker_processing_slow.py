"""End-to-end processing with the real Docling, OCR and tokenizer models."""

from __future__ import annotations

import pytest
from scb_core.knowledge import ConvertedSource
from scb_worker.processing import (
    CrawlSettings,
    PdfOcrPolicy,
    ProcessingLimits,
    SourceConverter,
    SourceProcessor,
)
from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
    SourceTooLargeError,
)
from worker_fakes import FakeResolver, Site, page
from worker_samples import SampleFiles

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def samples() -> SampleFiles:
    return SampleFiles()


@pytest.fixture(scope="module")
def processor() -> SourceProcessor:
    return SourceProcessor()


def all_text(result: ConvertedSource) -> str:
    return "\n".join(c.text for c in result.chunks)


class TestDocuments:
    async def test_docx_keeps_headings_and_tables(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        result = await processor.process_file("policy.docx", samples.docx())
        text = all_text(result)
        assert "two business days" in text and "thirty days" in text
        assert "Europe" in text
        assert any("Shipping Policy" in c.headings for c in result.chunks)
        assert any("Shipping Policy" in c.contextualized_text for c in result.chunks)
        assert "Shipping Policy" in result.topic_hints
        assert [c.ordinal for c in result.chunks] == list(range(len(result.chunks)))
        assert not any(c.flagged for c in result.chunks)

    async def test_pptx(self, processor: SourceProcessor, samples: SampleFiles) -> None:
        text = all_text(await processor.process_file("deck.pptx", samples.pptx()))
        assert "mobile app in March" in text and "twenty dollars" in text

    async def test_markdown_headings(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        result = await processor.process_file("guide.md", samples.markdown())
        assert any(c.headings[:1] == ["Guide"] for c in result.chunks)
        assert "Install the app" in all_text(result)

    async def test_plain_text(self, processor: SourceProcessor) -> None:
        result = await processor.process_file("notes.txt", b"First para.\n\nSecond para here.")
        assert "Second para here" in all_text(result)

    async def test_html_file(self, processor: SourceProcessor, samples: SampleFiles) -> None:
        result = await processor.process_file("page.html", samples.html())
        assert "support team answers within one day" in all_text(result)

    async def test_text_pdf(self, processor: SourceProcessor, samples: SampleFiles) -> None:
        pdf = samples.text_pdf(["Refunds are processed in five days", "Contact billing for help"])
        result = await processor.process_file("a.pdf", pdf)
        assert "Refunds are processed in five days" in all_text(result)
        assert result.chunks[0].location.page == 1

    async def test_text_pdf_has_no_page_images_by_default(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        pdf = samples.text_pdf(["Refunds are processed in five days"])
        result = await processor.process_file("a.pdf", pdf)
        assert not [i for i in result.images if i.kind == "page"]

    async def test_text_pdf_page_becomes_a_page_image(self, samples: SampleFiles) -> None:
        processor = SourceProcessor(limits=ProcessingLimits(max_page_images=50))
        pdf = samples.text_pdf(["Refunds are processed in five days", "Contact billing for help"])
        result = await processor.process_file("a.pdf", pdf)
        [page] = [i for i in result.images if i.kind == "page"]
        assert page.mime == "image/jpeg" and page.location.page == 1
        assert page.nearby_chunk_ordinals == [c.ordinal for c in result.chunks]
        assert "Refunds" in (page.ocr_text or "")
        assert result.chunks[0].context.endswith("(page 1)")

    @pytest.mark.parametrize(
        "policy",
        [PdfOcrPolicy(), PdfOcrPolicy(max_ocr_runs=1)],
        ids=["pass-per-run", "one-full-ocr-pass"],
    )
    async def test_mixed_pdf_keeps_every_page(
        self, samples: SampleFiles, policy: PdfOcrPolicy
    ) -> None:
        processor = SourceProcessor(converter=SourceConverter(policy=policy))
        # Page 1 needs at least `min_chars` of text to count as a real text layer.
        pdf = samples.mixed_pdf(
            ["Refunds are processed in five working days after approval"],
            ["Delivery takes three days"],
        )
        stages: list[str] = []

        async def record(stage: str) -> None:
            stages.append(stage)

        result = await processor.process_file("mixed.pdf", pdf, on_stage=record)
        assert "ocr" in stages
        text = all_text(result).lower()
        assert "refunds are processed in five working days after approval" in text
        assert "delivery takes three days" in text
        assert {c.location.page for c in result.chunks} == {1, 2}
        assert any("read with OCR" in w for w in result.warnings)

    async def test_csv_and_xlsx_do_not_need_docling(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        csv = await processor.process_file("people.csv", samples.csv())
        xlsx = await processor.process_file("book.xlsx", samples.xlsx())
        assert "Name: Person 0" in all_text(csv)
        assert "Name: Widget" in all_text(xlsx)

    async def test_chunks_fit_the_embedding_window(self, processor: SourceProcessor) -> None:
        sentences = " ".join(f"Sentence number {i} talks about widgets." for i in range(800))
        result = await processor.process_file("long.txt", sentences.encode())
        assert len(result.chunks) > 3
        chunker = processor._chunker
        assert all(chunker.count_tokens(c.contextualized_text) <= 512 for c in result.chunks)

    async def test_stage_callback_order(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        stages: list[str] = []

        async def record(stage: str) -> None:
            stages.append(stage)

        await processor.process_file("a.md", samples.markdown(), on_stage=record)
        assert stages == ["converting", "screening"]


class TestOcr:
    async def test_image_upload_is_ocrd_and_kept_as_image(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        png = samples.text_image(["Opening hours", "Monday to Friday"])
        result = await processor.process_file("hours.png", png)
        assert "opening hours" in all_text(result).lower()
        [image] = result.images
        assert image.mime == "image/png" and image.data == png
        assert "monday" in (image.ocr_text or "").lower()
        assert image.nearby_chunk_ordinals

    @pytest.mark.parametrize(
        ("name", "fmt"), [("a.jpg", "JPEG"), ("a.webp", "WEBP"), ("a.tiff", "TIFF")]
    )
    async def test_other_image_formats(
        self, processor: SourceProcessor, samples: SampleFiles, name: str, fmt: str
    ) -> None:
        result = await processor.process_file(name, samples.image_as(fmt, ["Warranty period"]))
        assert "warranty" in all_text(result).lower()
        assert (
            result.images[0].mime
            == {"a.jpg": "image/jpeg", "a.webp": "image/webp", "a.tiff": "image/tiff"}[name]
        )

    async def test_scanned_pdf_is_read_with_ocr(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        pdf = samples.scanned_pdf(["Delivery takes three days", "Free for orders over fifty"])
        result = await processor.process_file("scan.pdf", pdf)
        assert "delivery takes three days" in all_text(result).lower()

    async def test_image_without_text_is_still_a_knowledge_image(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        result = await processor.process_file("shapes.png", samples.photo_like_image())
        assert result.chunks == [] and len(result.images) == 1
        assert result.images[0].ocr_text is None

    async def test_docx_figure_is_extracted_with_caption_and_links(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        result = await processor.process_file("fig.docx", samples.docx(with_image=True))
        assert result.images, "the embedded picture should become a knowledge image"
        image = result.images[0]
        assert image.mime == "image/png" and image.data[:4] == b"\x89PNG"
        assert image.nearby_chunk_ordinals
        assert max(image.nearby_chunk_ordinals) < len(result.chunks)


class TestBadInputs:
    async def test_corrupt_pdf(self, processor: SourceProcessor) -> None:
        with pytest.raises(CorruptSourceError):
            await processor.process_file("a.pdf", b"%PDF-1.4\n garbage garbage no objects")

    async def test_truncated_docx(self, processor: SourceProcessor, samples: SampleFiles) -> None:
        with pytest.raises(CorruptSourceError):
            await processor.process_file("a.docx", samples.docx()[:200])

    async def test_password_protected_pdf(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        with pytest.raises(ProtectedSourceError):
            await processor.process_file("a.pdf", samples.encrypted_pdf())

    async def test_blank_image_has_no_text_but_is_an_image(
        self, processor: SourceProcessor
    ) -> None:
        import io

        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (200, 200), "white").save(buffer, format="PNG")
        result = await processor.process_file("blank.png", buffer.getvalue())
        assert result.chunks == []

    async def test_empty_text_file(self, processor: SourceProcessor) -> None:
        with pytest.raises(EmptySourceError):
            await processor.process_file("a.txt", b"   \n\n  ")

    async def test_markdown_with_only_whitespace_after_header(
        self, processor: SourceProcessor
    ) -> None:
        with pytest.raises(EmptySourceError):
            await processor.process_file("a.md", b"\n\n\n")

    async def test_zip_bomb_is_rejected_before_conversion(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        with pytest.raises(SourceTooLargeError):
            await processor.process_file("a.docx", samples.zip_bomb_docx())

    async def test_page_limit(self, samples: SampleFiles) -> None:
        strict = SourceProcessor(converter=SourceConverter(ProcessingLimits(max_pages=1)))
        with pytest.raises(SourceTooLargeError, match="pages"):
            await strict.process_file("a.pdf", samples.scanned_pdf(["one"], pages=3))

    async def test_unicode_and_control_characters(self, processor: SourceProcessor) -> None:
        text = "Привет мир. 日本語のテキスト。‮​ Emoji 🙂 and more words to read."
        result = await processor.process_file("u.txt", text.encode())
        assert "Привет" in all_text(result)


class TestScreening:
    async def test_secrets_and_vulnerability_text_are_held(
        self, processor: SourceProcessor
    ) -> None:
        body = (
            "Public intro about our product.\n\n"
            "Internal note: DB_PASSWORD = hunter2hunter2 on db1.corp (10.0.0.4).\n\n"
            "We patched CVE-2024-12345 last week.\n"
        )
        result = await processor.process_file("notes.txt", body.encode())
        reasons = {r for c in result.chunks for r in c.screen_reasons}
        assert any("password" in r for r in reasons)
        assert any("cve" in r for r in reasons)
        assert result.held_count >= 1

    async def test_extra_patterns_apply(self, processor: SourceProcessor) -> None:
        result = await processor.process_file(
            "a.txt", b"Our secret roadmap is public now.", extra_patterns=["roadmap"]
        )
        assert result.chunks[0].flagged

    async def test_image_ocr_text_is_screened(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        png = samples.text_image(["password: hunter2hunter2", "host 10.0.0.4"])
        result = await processor.process_file("console.png", png)
        assert result.images[0].flagged

    async def test_clean_content_is_not_flagged(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        result = await processor.process_file("g.md", samples.markdown())
        assert result.held_count == 0


class TestUrls:
    def _processor(self, site: Site, processor: SourceProcessor) -> SourceProcessor:
        return SourceProcessor(
            converter=processor._converter,
            chunker=processor._chunker,
            crawler=site.crawler(FakeResolver()),
        )

    async def test_single_url(self, processor: SourceProcessor, samples: SampleFiles) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        site.add("example.com", "/help", samples.html())
        result = await self._processor(site, processor).process_url(
            "https://example.com/help", CrawlSettings(delay_s=0)
        )
        assert "support team answers within one day" in all_text(result)
        assert result.chunks[0].location.url == "https://example.com/help"
        assert result.title == "Support Center"

    async def test_crawl_merges_pages_with_unique_ordinals(
        self, processor: SourceProcessor, samples: SampleFiles
    ) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        site.add("example.com", "/", page("/two", text="Welcome home page text"))
        site.add("example.com", "/two", samples.html(title="Two"))
        result = await self._processor(site, processor).process_url(
            "https://example.com/", CrawlSettings(delay_s=0, crawl=True)
        )
        assert [c.ordinal for c in result.chunks] == list(range(len(result.chunks)))
        assert {c.location.url for c in result.chunks} == {
            "https://example.com/",
            "https://example.com/two",
        }

    async def test_page_with_no_text(self, processor: SourceProcessor) -> None:
        site = Site()
        site.add("example.com", "/robots.txt", "", "text/plain", status=404)
        site.add("example.com", "/", "<html><body><script>var a=1;</script></body></html>")
        with pytest.raises(EmptySourceError):
            await self._processor(site, processor).process_url("https://example.com/")
