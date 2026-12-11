"""Pipeline output models: what the worker produces before anything is stored."""

from __future__ import annotations

import json
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from scb_core.db.enums import RelationMethod


class SourceLocation(BaseModel):
    """Where a chunk or image sits inside its source."""

    page: int | None = None
    sheet: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    url: str | None = None


class LinkRef(BaseModel):
    """An outgoing link: absolute URL plus the words that were linked."""

    url: str
    text: str = ""


class PageMeta(BaseModel):
    """What a web page says about itself, kept for a later link graph / ontology step."""

    url: str
    canonical: str | None = None
    title: str | None = None
    description: str | None = None
    json_ld: list[dict[str, Any]] = Field(default_factory=list)
    # Every link on the raw page, menus included: menus become edges, not chunks.
    links: list[LinkRef] = Field(default_factory=list)
    # "main", "article", "body" or "fallback" (main-content extraction found too little).
    extraction: str = "body"


class ScreenedDraft(BaseModel):
    """Shared screening outcome. Flagged items are held until an admin approves them."""

    screen_reasons: list[str] = Field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.screen_reasons)


class ChunkDraft(ScreenedDraft):
    """One retrievable passage.

    `text` is what a reader (and the answer model) sees. `context` is a short line
    that situates it (title, section path, page or URL, plus an optional model-written
    sentence). `contextualized_text` (context + text) is what gets embedded.
    `section_text` is no longer filled: sections are built at question time from
    approved chunks only, so held or excluded text never reaches an answer.
    """

    ordinal: int = Field(ge=0)
    text: str
    headings: list[str] = Field(default_factory=list)
    location: SourceLocation = Field(default_factory=SourceLocation)
    contextualized_text: str = ""
    context: str = ""
    section_text: str | None = None
    links: list[LinkRef] = Field(default_factory=list)


ImageKind = Literal["figure", "page", "upload"]


class ImageDraft(ScreenedDraft):
    """A figure, a rendered page or an uploaded image, with its text and nearby chunks."""

    model_config = ConfigDict(ser_json_bytes="base64")

    data: bytes = Field(repr=False)
    mime: str
    kind: ImageKind = "figure"
    caption: str | None = None
    ocr_text: str | None = None
    location: SourceLocation = Field(default_factory=SourceLocation)
    nearby_chunk_ordinals: list[int] = Field(default_factory=list)


class EntityDraft(BaseModel):
    """A named thing found in a source. `key` is unique within the source."""

    name: str
    norm_name: str
    type: str
    aliases: list[str] = Field(default_factory=list)
    # The page this entity stands for (a page title), if any.
    page_url: str | None = None
    # Chunk ordinal -> how often the chunk names the entity.
    mentions: dict[int, int] = Field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.type}:{self.norm_name}"


class RelationDraft(BaseModel):
    """`subject predicate object`, both ends given by `EntityDraft.key`."""

    subject: str
    predicate: str
    object: str
    method: RelationMethod
    chunk_ordinal: int | None = None
    weight: float = 1.0


class PageLinkDraft(BaseModel):
    """A link between two pages of the same site; URLs are normalised keys."""

    source_url: str
    target_key: str
    text: str = ""


class GraphDraft(BaseModel):
    """The source's slice of the knowledge graph (see scb_worker.processing.ontology)."""

    entities: list[EntityDraft] = Field(default_factory=list)
    relations: list[RelationDraft] = Field(default_factory=list)
    links: list[PageLinkDraft] = Field(default_factory=list)


class ConvertedSource(BaseModel):
    """Everything extracted from one source."""

    chunks: list[ChunkDraft] = Field(default_factory=list)
    images: list[ImageDraft] = Field(default_factory=list)
    topic_hints: list[str] = Field(default_factory=list)
    title: str | None = None
    description: str | None = None
    json_ld: list[dict[str, Any]] = Field(default_factory=list)
    pages: list[PageMeta] = Field(default_factory=list)
    graph: GraphDraft = Field(default_factory=GraphDraft)
    warnings: list[str] = Field(default_factory=list)

    @property
    def held_count(self) -> int:
        return sum(c.flagged for c in self.chunks) + sum(i.flagged for i in self.images)

    # Hard cap on the stored meta: the admin list and the worker read it often.
    META_MAX_BYTES: ClassVar[int] = 256 * 1024

    def source_meta(self) -> dict[str, Any]:
        """Small source-level metadata for the source row.

        Per-page JSON-LD and links stay out: the graph tables hold them (entities, page links).
        """
        pages = [
            page.model_dump(exclude={"json_ld", "links"}, exclude_none=True) for page in self.pages
        ]
        meta: dict[str, Any] = {"description": self.description, "pages": pages}
        total = len(pages)
        while pages and len(json.dumps(meta, default=str)) > self.META_MAX_BYTES:
            del pages[max(1, len(pages) // 2) :]
            meta["pages_total"] = total
        return meta
