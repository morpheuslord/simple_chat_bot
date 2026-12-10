"""Tunable limits for ingestion, with the spec defaults."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ProcessingLimits(BaseModel):
    """Caps that keep one source from starving the worker."""

    # Matches the admin API's upload cap. Large files need WORKER_MEMORY to match:
    # the worker holds one source in memory while converting it.
    max_file_bytes: int = Field(default=1024 * 1024 * 1024, gt=0)
    max_pages: int = Field(default=300, gt=0)
    max_chunk_tokens: int = Field(default=512, gt=0)
    # Zip-based formats (docx, xlsx, pptx): refuse suspicious expansion.
    max_unpacked_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    max_unpacked_ratio: int = Field(default=200, gt=0)
    max_archive_members: int = Field(default=5000, gt=0)
    max_table_rows: int = Field(default=200_000, gt=0)
    max_table_columns: int = Field(default=500, gt=0)
    max_cell_chars: int = Field(default=2000, gt=0)
    rows_per_chunk_max: int = Field(default=50, gt=0)
    document_timeout_s: float = Field(default=600.0, gt=0)
    max_images_per_source: int = Field(default=200, gt=0)
    min_image_side_px: int = Field(default=48, gt=0)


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
