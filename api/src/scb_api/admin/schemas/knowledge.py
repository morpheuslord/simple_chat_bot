"""Knowledge sources, chunks, images and the review queue."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Field

from .common import ApiModel, ItemState, PassageVia

SourceStatus = Literal[
    "queued", "converting", "ocr", "screening", "embedding", "ready", "needs_review", "failed"
]


class CrawlSettings(ApiModel):
    max_depth: Annotated[int, Field(ge=0, le=5)] = 1
    max_pages: Annotated[int, Field(ge=1, le=500)] = 50
    use_sitemap: bool = False
    recrawl_every_hours: Annotated[int, Field(ge=1, le=24 * 90)] | None = None


class SourceSettings(ApiModel):
    max_depth: int | None = None
    max_pages: int | None = None
    use_sitemap: bool | None = None
    recrawl_every_hours: int | None = None


class SourceCounts(ApiModel):
    chunks: int = 0
    held: int = 0
    excluded: int = 0
    images: int = 0


class SourceOut(ApiModel):
    id: UUID
    bot_id: UUID
    kind: Literal["url", "crawl", "file"]
    origin: str
    filename: str | None
    settings: SourceSettings
    status: SourceStatus
    error: str | None
    last_ingested_at: datetime | None
    counts: SourceCounts
    created_at: datetime


class SourceList(ApiModel):
    items: list[SourceOut]


class UrlSourceCreate(ApiModel):
    url: Annotated[str, Field(min_length=8, max_length=2048, pattern=r"^https?://[^\s]+$")]
    crawl: CrawlSettings | None = None


class ChunkOut(ApiModel):
    id: UUID
    source_id: UUID
    ordinal: int
    text: str
    headings: list[str]
    location: dict[str, Any]
    state: ItemState
    screen_reasons: list[str]
    image_ids: list[UUID]


class ImageOut(ApiModel):
    id: UUID
    source_id: UUID
    url: str
    caption: str | None
    ocr_text: str | None
    location: dict[str, Any]
    state: ItemState
    screen_reasons: list[str]


class ReviewItem(ApiModel):
    type: Literal["chunk", "image"]
    item: ChunkOut | ImageOut


class ReviewRef(ApiModel):
    type: Literal["chunk", "image"]
    id: UUID


class ReviewDecision(ApiModel):
    items: Annotated[list[ReviewRef], Field(min_length=1, max_length=500)]
    action: Literal["approve", "exclude"]


class ReviewResult(ApiModel):
    updated: int
    missing: list[UUID]


class StatePatch(ApiModel):
    state: ItemState


class PreviewRequest(ApiModel):
    question: Annotated[str, Field(min_length=1, max_length=500)]
    top_k: Annotated[int, Field(ge=1, le=20)] = 10


class PreviewPassage(ApiModel):
    chunk: ChunkOut
    score: float
    rank_vector: int | None
    rank_text: int | None
    # Why the passage is there: "search", "section" (search hit widened to its heading
    # section), "entity" or "link" (added by the knowledge graph; `matched` says by what).
    via: PassageVia = "search"
    matched: list[str] = Field(default_factory=list)
    # What the answer model gets besides the chunk: its section or its neighbours.
    section: str = ""
    context_before: str = ""
    context_after: str = ""


class PreviewOut(ApiModel):
    passages: list[PreviewPassage]
    images: list[ImageOut]
