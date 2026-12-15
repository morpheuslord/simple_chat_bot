"""Tunable limits for ingestion, with the spec defaults."""

from __future__ import annotations

from typing import Self

from pydantic import BaseModel, Field, model_validator


class ProcessingLimits(BaseModel):
    """Caps that keep one source from starving the worker."""

    # Matches the admin API's upload cap. Large files need WORKER_MEMORY to match:
    # the worker holds one source in memory while converting it.
    max_file_bytes: int = Field(default=1024 * 1024 * 1024, gt=0)
    max_pages: int = Field(default=300, gt=0)
    # The embedding model's window. Context line plus chunk text must fit in it.
    max_chunk_tokens: int = Field(default=512, gt=0)
    # Zip-based formats (docx, xlsx, pptx): refuse suspicious expansion.
    max_unpacked_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    max_unpacked_ratio: int = Field(default=200, gt=0)
    max_archive_members: int = Field(default=5000, gt=0)
    max_table_rows: int = Field(default=200_000, gt=0)
    max_table_columns: int = Field(default=500, gt=0)
    max_cell_chars: int = Field(default=2000, gt=0)
    rows_per_chunk_max: int = Field(default=50, gt=0)
    # Time Docling may spend on one document, all of its passes together, counted from when
    # conversion starts: `document_timeout_s` for any document, plus
    # `document_timeout_per_page_s` for each PDF page, never more than
    # `max_document_timeout_s`. A fixed limit cannot suit both a 3-page letter and a
    # 300-page manual, so the allowance grows with the page count.
    # WORKER_DOCUMENT_TIMEOUT_S and WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S set the first two.
    # The worker sets the ceiling from WORKER_JOB_TIMEOUT_S, so the rest of the job still
    # fits after the slowest conversion it allows.
    document_timeout_s: float = Field(default=1200.0, gt=0, allow_inf_nan=False)
    document_timeout_per_page_s: float = Field(default=6.0, ge=0, allow_inf_nan=False)
    max_document_timeout_s: float = Field(default=2700.0, gt=0, allow_inf_nan=False)
    max_images_per_source: int = Field(default=200, gt=0)
    min_image_side_px: int = Field(default=48, gt=0)
    # Rendered PDF pages kept as page images (they count towards max_images_per_source).
    # Off by default: every image waits for a person to approve it, so page images would
    # put every PDF in the review queue. WORKER_PAGE_IMAGES turns them on (50 per source).
    max_page_images: int = Field(default=0, ge=0)
    page_image_scale: float = Field(default=1.5, gt=0, le=4)
    page_image_max_width: int = Field(default=1000, ge=100)
    page_image_quality: int = Field(default=80, ge=30, le=95)

    @model_validator(mode="after")
    def _ceiling_covers_the_base(self) -> Self:
        """A ceiling below the base allowance would quietly overrule it, so refuse it."""
        if self.max_document_timeout_s < self.document_timeout_s:
            raise ValueError(
                f"max_document_timeout_s ({self.max_document_timeout_s:g} s) must be at least "
                f"document_timeout_s ({self.document_timeout_s:g} s)."
            )
        return self

    def document_timeout_for(self, pages: int) -> float:
        """Seconds Docling may spend on a document with this many pages.

        Formats without pages (and PDFs that could not be counted) pass 0 and get the base.
        """
        allowance = self.document_timeout_s + self.document_timeout_per_page_s * max(pages, 0)
        return min(allowance, self.max_document_timeout_s)


class ChunkingSettings(BaseModel):
    """How text is cut into retrievable passages (token counts use the embedding tokenizer)."""

    # Chunk text, leaving room under max_chunk_tokens for the context line.
    target_tokens: int = Field(default=400, gt=0)
    # Share of a chunk repeated at the start of the next one in the same section.
    overlap_ratio: float = Field(default=0.15, ge=0, lt=0.5)
    # Smaller chunks are merged into a neighbour from the same part of the document.
    min_tokens: int = Field(default=60, ge=0)
    # A passage whose text is mostly link words is navigation, not content.
    max_link_density: float = Field(default=0.6, gt=0, le=1)


class PdfOcrPolicy(BaseModel):
    """When a PDF page's text layer is too poor to trust, so the page is OCR'd instead."""

    min_chars: int = Field(default=40, ge=0)
    max_garbage_ratio: float = Field(default=0.25, ge=0, le=1)
    min_word_ratio: float = Field(default=0.5, ge=0, le=1)
    # A page mostly covered by pictures, with little text, is a scan.
    max_image_coverage: float = Field(default=0.5, ge=0, le=1)
    image_page_max_chars: int = Field(default=200, ge=0)
    # Every run of same-decision pages reparses the whole file, so past this many runs
    # (or when OCR pages are more than `full_ocr_share` of the document) one full-page OCR
    # pass is cheaper.
    max_ocr_runs: int = Field(default=4, ge=1)
    full_ocr_share: float = Field(default=0.5, gt=0, le=1)
    # Longest single Docling pass. A 188-page manual becomes a handful of passes, each
    # with its own log line, instead of one silent half hour.
    max_pages_per_pass: int = Field(default=40, ge=1)


class HtmlSettings(BaseModel):
    """Main-content extraction and cross-page clean-up for web pages."""

    # <main> or a lone <article> shorter than this is ignored for the cleaned body.
    min_main_chars: int = Field(default=200, ge=0)
    # Cleaned text shorter than this means clean-up went too far: use the whole body.
    min_content_chars: int = Field(default=50, ge=0)
    max_links_per_page: int = Field(default=300, ge=0)
    max_json_ld_blocks: int = Field(default=20, ge=0)
    max_json_ld_bytes: int = Field(default=100_000, gt=0)
    # A text block on at least this many pages, and this share of a crawl, is boilerplate.
    repeat_min_pages: int = Field(default=3, ge=2)
    repeat_min_ratio: float = Field(default=0.3, gt=0, le=1)


class CrawlSettings(BaseModel):
    """What one crawl may do."""

    crawl: bool = False
    max_depth: int = Field(default=2, ge=0, le=10)
    max_pages: int = Field(default=50, ge=1, le=1000)
    use_sitemap: bool = False
    max_page_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    request_timeout_s: float = Field(default=15.0, gt=0)
    max_redirects: int = Field(default=5, ge=0, le=10)
    delay_s: float = Field(default=0.2, ge=0)
    user_agent: str = "SourceLockedBot-Crawler/1.0"


class OntologySettings(BaseModel):
    """Caps on the knowledge graph one source may add (see processing.ontology)."""

    enabled: bool = True
    max_entities: int = Field(default=500, ge=0)
    max_relations: int = Field(default=2000, ge=0)
    max_links: int = Field(default=2000, ge=0)
    max_aliases: int = Field(default=12, ge=0)
    max_name_chars: int = Field(default=120, ge=10, le=200)
    # Mentions kept per entity (most frequent first) and textual mentions per chunk.
    max_mentions_per_entity: int = Field(default=50, ge=0)
    max_entities_per_chunk: int = Field(default=10, ge=0)
    # A capitalised phrase or acronym must appear in this many chunks to become a term.
    min_term_chunks: int = Field(default=2, ge=1)
    # A name found in more than this share of chunks (the brand, say) says nothing about
    # any one chunk: its text mentions are dropped once a source has `ubiquitous_min_chunks`.
    ubiquitous_share: float = Field(default=0.3, gt=0, le=1)
    ubiquitous_min_chunks: int = Field(default=10, ge=1)
    max_json_ld_depth: int = Field(default=3, ge=0, le=6)
