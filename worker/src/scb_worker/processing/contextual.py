"""Optional model-written context for chunks ("contextual retrieval"). Off by default.

After screening and before embedding, a model reads the part of the document a chunk
comes from and writes one or two sentences that situate the chunk in it. The sentence
joins the chunk's context line, so it is embedded and searchable with the chunk.
Nothing here calls a model by itself: a `ChunkContextualizer` has to be supplied (for
example one built on the provider factory), and `ContextualRetrievalSettings.enabled`
has to be on.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import ClassVar

from pydantic import BaseModel, Field
from scb_core.knowledge.models import ChunkDraft, ConvertedSource
from scb_core.screening import SensitivityScanner

from scb_worker.processing.chunker import KnowledgeChunker

log = logging.getLogger(__name__)


class ContextualRetrievalSettings(BaseModel):
    """Switch and cost caps for the model step."""

    enabled: bool = False
    # Chunks per source that get a model-written context; the rest keep the plain line.
    max_chunks: int = Field(default=300, ge=0)
    # Tokens of surrounding document sent with each chunk.
    max_document_tokens: int = Field(default=3000, gt=0)
    # All input tokens for one source, a hard stop on cost.
    max_input_tokens: int = Field(default=2_000_000, gt=0)
    # Very short chunks are not worth a model call.
    min_chunk_tokens: int = Field(default=80, ge=0)
    max_context_chars: int = Field(default=400, gt=0)


class ContextRequest(BaseModel):
    """What the model sees for one chunk."""

    PROMPT: ClassVar[str] = (
        "<document>\n{document}\n</document>\n"
        "Here is the chunk we want to situate within the whole document\n"
        "<chunk>\n{chunk}\n</chunk>\n"
        "Please give a short succinct context to situate this chunk within the overall "
        "document for the purposes of improving search retrieval of the chunk. "
        "Answer only with the succinct context and nothing else."
    )

    title: str | None = None
    document: str
    chunk: str

    def prompt(self) -> str:
        document = f"{self.title}\n\n{self.document}" if self.title else self.document
        return self.PROMPT.format(document=document, chunk=self.chunk)


class ChunkContextualizer(ABC):
    """Writes the situating sentence for one chunk. Implementations call a model."""

    @abstractmethod
    async def situate(self, request: ContextRequest) -> str:
        """One or two plain sentences; an empty string means "no context"."""


class ContextualRetrieval:
    """Applies a `ChunkContextualizer` to a screened source within the cost caps.

    It runs after screening. Flagged chunks get no call, and their text is never part
    of the document shown for another chunk, so held text cannot leave the source
    through a model prompt. Each new sentence is screened in turn: one that trips the
    scanner flags its chunk, which is then held like any other. A failing call never
    fails the source: that chunk keeps its deterministic context.
    """

    def __init__(
        self,
        chunker: KnowledgeChunker,
        contextualizer: ChunkContextualizer | None = None,
        settings: ContextualRetrievalSettings | None = None,
        scanner: SensitivityScanner | None = None,
    ) -> None:
        self._chunker = chunker
        self._contextualizer = contextualizer
        self._settings = settings or ContextualRetrievalSettings()
        self._scanner = scanner or SensitivityScanner()

    @property
    def active(self) -> bool:
        return self._settings.enabled and self._contextualizer is not None

    async def apply(self, result: ConvertedSource, extra_patterns: list[str] | None = None) -> int:
        """Add model context to the source's unflagged chunks. Returns how many got one.

        Call it after screening; `extra_patterns` are the bot's own screening patterns.
        """
        if not self.active or self._contextualizer is None:
            return 0
        settings = self._settings
        counter = self._chunker.counter
        clean = [c for c in result.chunks if not c.flagged]
        documents: dict[tuple[str, tuple[str, ...] | None], str] = {}
        spent = 0
        done = 0
        for chunk in clean:
            if done >= settings.max_chunks:
                break
            if counter.count(chunk.text) < settings.min_chunk_tokens:
                continue
            document = counter.truncate(
                self._document(chunk, clean, documents), settings.max_document_tokens
            )
            request = ContextRequest(
                title=self._title(result, chunk), document=document, chunk=chunk.text
            )
            cost = counter.count(request.prompt())
            if spent + cost > settings.max_input_tokens:
                result.warnings.append("Model context stopped early: the token cap was reached.")
                break
            spent += cost
            try:
                sentence = await self._contextualizer.situate(request)
            except Exception:
                log.warning("contextual retrieval failed for one chunk")
                continue
            sentence = " ".join(sentence.split())[: settings.max_context_chars]
            if sentence:
                # The model may repeat or invent something sensitive: hold the chunk if so.
                reasons = self._scanner.scan(sentence, extra_patterns or []).reasons
                chunk.screen_reasons = list(dict.fromkeys([*chunk.screen_reasons, *reasons]))
                self._chunker.contextualize(chunk, self._title(result, chunk), extra=sentence)
                done += 1
        return done

    @staticmethod
    def _document(
        chunk: ChunkDraft,
        clean: list[ChunkDraft],
        documents: dict[tuple[str, tuple[str, ...] | None], str],
    ) -> str:
        """The chunk's heading section, else its page or file, from unflagged chunks only."""
        url = chunk.location.url or ""
        headings = tuple(chunk.headings) or None
        if headings is not None:
            key = (url, headings)
            if key not in documents:
                documents[key] = "\n\n".join(
                    c.text
                    for c in clean
                    if (c.location.url or "") == url and tuple(c.headings) == headings
                )
            # A section that is only this chunk says nothing more: use the page.
            if documents[key].strip() != chunk.text.strip():
                return documents[key]
        page = (url, None)
        if page not in documents:
            documents[page] = "\n\n".join(c.text for c in clean if (c.location.url or "") == url)
        return documents[page]

    @staticmethod
    def _title(result: ConvertedSource, chunk: ChunkDraft) -> str | None:
        if chunk.location.url:
            for page in result.pages:
                if page.url == chunk.location.url:
                    return page.title or result.title
        return result.title
