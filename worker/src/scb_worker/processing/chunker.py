"""Section-aware chunking with overlap, sized in the embedding model's tokens."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any, ClassVar
from urllib.parse import urlsplit

from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
    DocChunk,
    HierarchicalChunker,
)
from docling_core.transforms.serializer.base import BaseDocSerializer
from docling_core.transforms.serializer.markdown import MarkdownParams
from docling_core.types.doc import DoclingDocument, SectionHeaderItem, TitleItem
from pydantic import BaseModel, Field
from scb_core.knowledge.embedding import KnowledgeEmbedder
from scb_core.knowledge.models import ChunkDraft, LinkRef, SourceLocation

from scb_worker.processing.limits import ChunkingSettings


class TokenCounter:
    """Counts and trims text in the embedding model's tokens. Loads the tokenizer on first use."""

    def __init__(self, model_name: str = KnowledgeEmbedder.MODEL_NAME) -> None:
        self._model_name = model_name
        self._tokenizer: Any = None

    def _get(self) -> Any:
        if self._tokenizer is None:
            from transformers import AutoTokenizer

            tokenizer = AutoTokenizer.from_pretrained(self._model_name)
            # Counting long texts is fine here; silence the "longer than the model" warning.
            tokenizer.model_max_length = 10**9
            self._tokenizer = tokenizer
        return self._tokenizer

    def _offsets(self, text: str) -> list[tuple[int, int]]:
        encoded = self._get()(text, add_special_tokens=False, return_offsets_mapping=True)
        return [tuple(pair) for pair in encoded["offset_mapping"]]

    def count(self, text: str) -> int:
        return len(self._get()(text, add_special_tokens=False)["input_ids"])

    def truncate(self, text: str, max_tokens: int) -> str:
        """The longest start of `text` that fits in `max_tokens`."""
        if max_tokens <= 0:
            return ""
        offsets = self._offsets(text)
        if len(offsets) <= max_tokens:
            return text
        return text[: offsets[max_tokens - 1][1]]

    def tail(self, text: str, max_tokens: int) -> str:
        """The longest end of `text` that fits in `max_tokens`."""
        if max_tokens <= 0:
            return ""
        offsets = self._offsets(text)
        if len(offsets) <= max_tokens:
            return text
        return text[offsets[-max_tokens][0] :]


class ChunkedDocument(BaseModel):
    """Chunks plus each chunk's span in reading order (used to place images)."""

    chunks: list[ChunkDraft] = Field(default_factory=list)
    spans: list[tuple[int, int]] = Field(default_factory=list)


class _Unit(BaseModel):
    """One structural element (paragraph, list, table) under its heading path."""

    text: str
    headings: tuple[str, ...] = ()
    location: SourceLocation = Field(default_factory=SourceLocation)
    span: tuple[int, int] = (0, 0)
    links: list[LinkRef] = Field(default_factory=list)
    link_chars: int = 0


class _Piece(BaseModel):
    """A slice of a unit small enough to pack."""

    text: str
    unit: int
    tokens: int


class _Window(BaseModel):
    """A chunk being built: packed pieces from one section."""

    pieces: list[_Piece] = Field(default_factory=list)
    headings: tuple[str, ...] = ()
    tokens: int = 0
    # Text merged in from a small neighbour, already joined (with its heading line).
    merged_text: str | None = None

    def text(self) -> str:
        if self.merged_text is not None:
            return self.merged_text
        out = ""
        previous = -1
        for piece in self.pieces:
            if out:
                out += " " if piece.unit == previous else "\n"
            out += piece.text
            previous = piece.unit
        return out

    def units(self) -> list[int]:
        return list(dict.fromkeys(piece.unit for piece in self.pieces))


class _PlainTextSerializers(ChunkingSerializerProvider):
    """Chunk text without Markdown emphasis, link targets or picture placeholders.

    Links are kept separately. A picture with no text must not become a chunk, so its
    placeholder is empty; a caption is real text and stays.
    """

    def get_serializer(self, doc: DoclingDocument) -> BaseDocSerializer:
        return ChunkingDocSerializer(
            doc=doc,
            params=MarkdownParams(
                include_formatting=False, include_hyperlinks=False, image_placeholder=""
            ),
        )


class KnowledgeChunker:
    """Splits a DoclingDocument into self-contained chunks that fit the embedding model.

    Chunks never cross a heading section: a piece too small to stand alone is merged
    into a neighbour from the same section only. Merging across sections would let one
    flagged line hold (and hide) a different section's clean text, since screening
    and review work per chunk. A section longer than `target_tokens` becomes several chunks, each
    starting with the last sentences of the one before (`overlap_ratio`). Passages
    that are mostly link words (menus, link lists) are dropped. Every chunk gets a
    context line (title, section path, page or URL) that is embedded with it.

    No section text is stored with a chunk: the answer side builds a chunk's section
    when a question is asked, from the chunks that are approved at that moment, so a
    held or excluded chunk can never reach an answer through a sibling.
    """

    SENTENCE_END: ClassVar[re.Pattern[str]] = re.compile(r"(?<=[.!?;:])\s+|\n+")
    # The tokenizer adds [CLS] and [SEP] around every embedded text.
    SPECIAL_TOKENS: ClassVar[int] = 2
    MAX_TITLE_CHARS: ClassVar[int] = 120
    MAX_HEADING_CHARS: ClassVar[int] = 80
    MAX_PATH_HEADINGS: ClassVar[int] = 3

    def __init__(
        self,
        max_tokens: int = 512,
        model_name: str = KnowledgeEmbedder.MODEL_NAME,
        settings: ChunkingSettings | None = None,
        counter: TokenCounter | None = None,
    ) -> None:
        self._max_tokens = max_tokens
        self._settings = settings or ChunkingSettings()
        self._counter = counter or TokenCounter(model_name)
        self._target = min(self._settings.target_tokens, max_tokens - self.SPECIAL_TOKENS - 16)
        self._splitter = HierarchicalChunker(serializer_provider=_PlainTextSerializers())

    @property
    def max_tokens(self) -> int:
        return self._max_tokens

    @property
    def settings(self) -> ChunkingSettings:
        return self._settings

    @property
    def counter(self) -> TokenCounter:
        return self._counter

    def count_tokens(self, text: str) -> int:
        return self._counter.count(text)

    # Chunking

    def chunk(
        self, document: DoclingDocument, title: str | None = None, url: str | None = None
    ) -> ChunkedDocument:
        """Chunks in reading order. `title` and `url` go into each chunk's context line."""
        units = [u for u in self._units(document) if not self._link_heavy(u.text, u.link_chars)]
        units = self._with_bare_headings(document, units) if units else []
        if not units:
            units = self._heading_units(document)
        windows = self._merge_small(
            [w for section in self._sections(units) for w in self._windows(section, units)]
        )
        result = ChunkedDocument()
        for window in windows:
            text = window.text().strip()
            members = [units[i] for i in window.units()]
            links = self._links(members, text)
            link_chars = sum(len(link.text.replace(" ", "")) for link in links)
            if not text or self._link_heavy(text, link_chars):
                continue
            draft = ChunkDraft(
                ordinal=len(result.chunks),
                text=text,
                headings=list(window.headings),
                location=(members[0].location if members else SourceLocation()).model_copy(
                    update={"url": url} if url else {}
                ),
                links=links,
            )
            self.contextualize(draft, title)
            result.chunks.append(draft)
            spans = [m.span for m in members] or [(0, 0)]
            result.spans.append((min(s[0] for s in spans), max(s[1] for s in spans)))
        return result

    def _units(self, document: DoclingDocument) -> Iterator[_Unit]:
        order = {item.self_ref: index for index, (item, _) in enumerate(document.iterate_items())}
        for raw in self._splitter.chunk(dl_doc=document):
            if not isinstance(raw, DocChunk):
                continue
            text = raw.text.strip()
            if not text:
                continue
            items = raw.meta.doc_items
            positions = [order[i.self_ref] for i in items if i.self_ref in order]
            links, link_chars = self._item_links(document, items)
            yield _Unit(
                text=text,
                headings=tuple(raw.meta.headings or ()),
                location=self._location(items),
                span=(min(positions), max(positions)) if positions else (0, 0),
                links=links,
                link_chars=link_chars,
            )

    @staticmethod
    def _item_links(document: DoclingDocument, items: list[Any]) -> tuple[list[LinkRef], int]:
        """Links inside the items (list entries keep theirs on child text items)."""
        links: dict[str, str] = {}
        link_chars = 0
        seen: set[str] = set()
        for top in items:
            for item, _ in document.iterate_items(root=top, with_groups=True):
                if item.self_ref in seen:
                    continue
                seen.add(item.self_ref)
                target = getattr(item, "hyperlink", None)
                words = " ".join(str(getattr(item, "text", "") or "").split())
                if target is None or not words:
                    continue
                link_chars += len(words.replace(" ", ""))
                url = str(target)
                if url.startswith(("http://", "https://")):
                    links.setdefault(url, words)
        return [LinkRef(url=u, text=t) for u, t in links.items()], link_chars

    @classmethod
    def _with_bare_headings(cls, document: DoclingDocument, units: list[_Unit]) -> list[_Unit]:
        """In paged documents, keep a heading that nothing follows when it ends its page
        or the document. Web pages have no pages, and a dangling heading there is noise.

        Docling puts heading text only in the chunk's heading path, so a heading with
        no body is lost. That is normal for a parent heading followed by its first
        sub-heading (it lives on in the sub-section's path), but OCR often labels the
        only line of a scanned page as a heading, and that text must not vanish.
        """
        heads = [
            (index, item)
            for index, (item, _) in enumerate(document.iterate_items())
            if isinstance(item, TitleItem | SectionHeaderItem) and item.text.strip()
        ]
        if not heads:
            return units
        starts = [u.span[0] for u in units]
        extra: list[_Unit] = []
        for n, (position, item) in enumerate(heads):
            following = heads[n + 1] if n + 1 < len(heads) else None
            end = following[0] if following else None
            if any(position < s and (end is None or s < end) for s in starts):
                continue  # it has a body
            page = cls._location([item]).page
            if page is None:
                continue
            if following is not None and cls._location([following[1]]).page == page:
                continue  # a parent heading: its text stays in the sub-section's path
            text = item.text.strip()
            extra.append(
                _Unit(
                    text=text,
                    headings=(text,),
                    location=cls._location([item]),
                    span=(position, position),
                )
            )
        return sorted([*units, *extra], key=lambda u: u.span[0]) if extra else units

    @staticmethod
    def _heading_units(document: DoclingDocument) -> list[_Unit]:
        """Only headings in the document (common in OCR output): keep them as text."""
        headings = [
            item
            for item, _ in document.iterate_items()
            if isinstance(item, TitleItem | SectionHeaderItem) and item.text.strip()
        ]
        if not headings:
            return []
        text = "\n".join(item.text.strip() for item in headings)
        return [_Unit(text=text, location=KnowledgeChunker._location(headings))]

    def _link_heavy(self, text: str, link_chars: int) -> bool:
        letters = len("".join(text.split()))
        return letters > 0 and link_chars / letters >= self._settings.max_link_density

    @staticmethod
    def _sections(units: list[_Unit]) -> Iterator[list[int]]:
        """Runs of consecutive units under the same heading path."""
        current: list[int] = []
        for index, unit in enumerate(units):
            if current and units[current[-1]].headings != unit.headings:
                yield current
                current = []
            current.append(index)
        if current:
            yield current

    def _windows(self, section: list[int], units: list[_Unit]) -> list[_Window]:
        target = self._target
        overlap = int(target * self._settings.overlap_ratio)
        headings = units[section[0]].headings
        windows: list[_Window] = []
        current = _Window(headings=headings)
        for index in section:
            for piece in self._pieces(units[index].text, index):
                if current.pieces and current.tokens + piece.tokens > target:
                    windows.append(current)
                    current = _Window(headings=headings)
                    for carried in self._overlap(windows[-1], min(overlap, target - piece.tokens)):
                        current.pieces.append(carried)
                        current.tokens += carried.tokens
                current.pieces.append(piece)
                current.tokens += piece.tokens
        if current.pieces:
            windows.append(current)
        return windows

    def _pieces(self, text: str, unit: int) -> Iterator[_Piece]:
        tokens = self._counter.count(text)
        if tokens <= self._target:
            yield _Piece(text=text, unit=unit, tokens=tokens)
            return
        for sentence in self.SENTENCE_END.split(text):
            sentence = sentence.strip()
            while sentence:
                size = self._counter.count(sentence)
                if size <= self._target:
                    yield _Piece(text=sentence, unit=unit, tokens=size)
                    break
                head = self._counter.truncate(sentence, self._target).rstrip()
                if not head:  # a single token longer than the window: cannot happen, but stop
                    break
                yield _Piece(text=head, unit=unit, tokens=self._counter.count(head))
                sentence = sentence[len(head) :].strip()

    def _overlap(self, previous: _Window, budget: int) -> list[_Piece]:
        """The last sentences of the previous chunk, up to `budget` tokens."""
        if budget <= 0:
            return []
        carried: list[_Piece] = []
        used = 0
        for piece in reversed(previous.pieces):
            if used + piece.tokens > budget:
                if not carried:
                    tail = self._counter.tail(piece.text, budget).strip()
                    if tail:
                        carried.append(
                            _Piece(text=tail, unit=piece.unit, tokens=self._counter.count(tail))
                        )
                break
            carried.append(piece)
            used += piece.tokens
        # Never carry the whole previous chunk: that would only repeat it.
        if len(carried) == len(previous.pieces):
            carried = carried[:-1]
        return list(reversed(carried))

    def _merge_small(self, windows: list[_Window]) -> list[_Window]:
        """Fold chunks under `min_tokens` into a neighbour from the same heading section."""
        limit = self._target + self._settings.min_tokens
        out: list[_Window] = []
        carry: _Window | None = None
        for window in windows:
            if carry is not None:
                if self._related(carry.headings, window.headings) and (
                    carry.tokens + window.tokens <= limit
                ):
                    window = self._join(carry, window)
                else:
                    out.append(carry)
                carry = None
            small = window.tokens < self._settings.min_tokens
            if small and out and self._related(out[-1].headings, window.headings):
                if out[-1].tokens + window.tokens <= limit:
                    out[-1] = self._join(out[-1], window)
                    continue
            if small:
                carry = window
                continue
            out.append(window)
        if carry is not None:
            out.append(carry)
        return out

    @staticmethod
    def _related(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
        return a == b

    @staticmethod
    def _join(first: _Window, second: _Window) -> _Window:
        shared: list[str] = []
        for left, right in zip(first.headings, second.headings, strict=False):
            if left != right:
                break
            shared.append(left)
        if second.headings == first.headings:
            parts = [first.text(), second.text()]
        else:
            # The chunk keeps only the shared heading path, so each part keeps its own
            # deeper headings as lines and no words are lost.
            parts = [*first.headings[len(shared) :], first.text()]
            parts += [*second.headings[len(shared) :], second.text()]
        return _Window(
            pieces=[*first.pieces, *second.pieces],
            headings=tuple(shared) if second.headings != first.headings else first.headings,
            tokens=first.tokens + second.tokens,
            merged_text="\n".join(p for p in parts if p),
        )

    @staticmethod
    def _links(members: Iterable[_Unit], text: str) -> list[LinkRef]:
        found: dict[str, LinkRef] = {}
        for unit in members:
            for link in unit.links:
                if link.url not in found and link.text in text:
                    found[link.url] = link
        return list(found.values())

    # Context

    def contextualize(
        self, chunk: ChunkDraft, title: str | None = None, extra: str | None = None
    ) -> None:
        """Set `context` and the embedded `contextualized_text` (always within the window)."""
        budget = self._max_tokens - self.SPECIAL_TOKENS
        text = chunk.text
        if self._counter.count(text) > budget - 8:
            text = self._counter.truncate(text, budget - 8)
        context = self.context_line(chunk, title)
        if extra and extra.strip():
            context = f"{context}\n{extra.strip()}" if context else extra.strip()
        room = budget - self._counter.count(text) - 1
        if context and self._counter.count(context) > room:
            context = self._counter.truncate(context, room).rstrip()
        chunk.context = context
        chunk.contextualized_text = f"{context}\n{text}" if context else text

    def context_line(self, chunk: ChunkDraft, title: str | None) -> str:
        """`Title > Section > Subsection (where)`, all short."""
        path: list[str] = []
        clean_title = " ".join((title or "").split())[: self.MAX_TITLE_CHARS]
        if clean_title:
            path.append(clean_title)
        headings = [" ".join(h.split())[: self.MAX_HEADING_CHARS] for h in chunk.headings]
        headings = [h for h in headings if h and h.lower() != clean_title.lower()]
        path += headings[-self.MAX_PATH_HEADINGS :]
        line = " > ".join(path)
        where = self._where(chunk.location)
        if where:
            line = f"{line} ({where})" if line else where
        return line

    @staticmethod
    def _where(location: SourceLocation) -> str:
        if location.url:
            parts = urlsplit(location.url)
            return f"{parts.netloc}{parts.path}".rstrip("/") or location.url
        if location.sheet:
            if location.row_start is not None:
                return f"sheet {location.sheet}, rows {location.row_start}-{location.row_end}"
            return f"sheet {location.sheet}"
        if location.page is not None:
            return f"page {location.page}"
        return ""

    @staticmethod
    def _location(items: list[Any]) -> SourceLocation:
        for item in items:
            for prov in getattr(item, "prov", None) or []:
                box = prov.bbox
                return SourceLocation(
                    page=prov.page_no, bbox=(box.l, box.t, box.r, box.b) if box else None
                )
        return SourceLocation()
