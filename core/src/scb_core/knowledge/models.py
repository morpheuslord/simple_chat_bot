"""Pipeline output models: what the worker produces before anything is stored."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class SourceLocation(BaseModel):
    """Where a chunk or image sits inside its source."""

    page: int | None = None
    sheet: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    url: str | None = None


class ScreenedDraft(BaseModel):
    """Shared screening outcome. Flagged items are held until an admin approves them."""

    screen_reasons: list[str] = Field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.screen_reasons)


class ChunkDraft(ScreenedDraft):
    """One retrievable passage. `contextualized_text` (headings + text) is what gets embedded."""

    ordinal: int = Field(ge=0)
    text: str
    headings: list[str] = Field(default_factory=list)
    location: SourceLocation = Field(default_factory=SourceLocation)
    contextualized_text: str = ""


class ImageDraft(ScreenedDraft):
    """A figure or uploaded image with its caption, OCR text and nearby chunks."""

    model_config = ConfigDict(ser_json_bytes="base64")

    data: bytes = Field(repr=False)
    mime: str
    caption: str | None = None
    ocr_text: str | None = None
    location: SourceLocation = Field(default_factory=SourceLocation)
    nearby_chunk_ordinals: list[int] = Field(default_factory=list)


class ConvertedSource(BaseModel):
    """Everything extracted from one source."""

    chunks: list[ChunkDraft] = Field(default_factory=list)
    images: list[ImageDraft] = Field(default_factory=list)
    topic_hints: list[str] = Field(default_factory=list)
    title: str | None = None
    warnings: list[str] = Field(default_factory=list)

    @property
    def held_count(self) -> int:
        return sum(c.flagged for c in self.chunks) + sum(i.flagged for i in self.images)
