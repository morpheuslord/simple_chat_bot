"""Token-aware chunking with Docling's HybridChunker and the embedding model's tokenizer."""

from __future__ import annotations

from docling.chunking import HybridChunker
from docling_core.transforms.chunker.hierarchical_chunker import DocChunk
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc import DoclingDocument
from pydantic import BaseModel, Field
from scb_core.knowledge import ChunkDraft, SourceLocation
from scb_core.knowledge.embedding import KnowledgeEmbedder
from transformers import AutoTokenizer


class ChunkedDocument(BaseModel):
    """Chunks plus each chunk's span in reading order (used to place images)."""

    chunks: list[ChunkDraft] = Field(default_factory=list)
    spans: list[tuple[int, int]] = Field(default_factory=list)


class KnowledgeChunker:
    """Splits a DoclingDocument into chunks that fit the embedding model."""

    def __init__(
        self, max_tokens: int = 512, model_name: str = KnowledgeEmbedder.MODEL_NAME
    ) -> None:
        self._max_tokens = max_tokens
        self._model_name = model_name
        self._chunker: HybridChunker | None = None

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    def _get_chunker(self) -> HybridChunker:
        if self._chunker is None:
            tokenizer = HuggingFaceTokenizer(
                tokenizer=AutoTokenizer.from_pretrained(self._model_name),
                max_tokens=self._max_tokens,
            )
            self._chunker = HybridChunker(
                tokenizer=tokenizer, merge_peers=True, always_emit_headings=True
            )
        return self._chunker

    def count_tokens(self, text: str) -> int:
        return self._get_chunker().tokenizer.count_tokens(text)

    def chunk(self, document: DoclingDocument) -> ChunkedDocument:
        chunker = self._get_chunker()
        order = {item.self_ref: index for index, (item, _) in enumerate(document.iterate_items())}
        result = ChunkedDocument()
        for raw in chunker.chunk(dl_doc=document):
            if not isinstance(raw, DocChunk):
                continue
            headings = list(raw.meta.headings or [])
            # A heading with no body (common in OCR output) is still worth keeping.
            text = raw.text.strip() or " ".join(headings)
            if not text:
                continue
            items = raw.meta.doc_items
            positions = [order[i.self_ref] for i in items if i.self_ref in order]
            result.spans.append((min(positions), max(positions)) if positions else (0, 0))
            result.chunks.append(
                ChunkDraft(
                    ordinal=len(result.chunks),
                    text=text,
                    headings=headings,
                    location=self._location(items),
                    contextualized_text=chunker.contextualize(raw),
                )
            )
        return result

    @staticmethod
    def _location(items: list) -> SourceLocation:  # type: ignore[type-arg]
        for item in items:
            for prov in getattr(item, "prov", None) or []:
                box = prov.bbox
                return SourceLocation(
                    page=prov.page_no, bbox=(box.l, box.t, box.r, box.b) if box else None
                )
        return SourceLocation()
