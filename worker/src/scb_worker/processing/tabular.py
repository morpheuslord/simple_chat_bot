"""CSV and XLSX rows rendered as `Column: value; ...` text, chunked by row groups."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any, ClassVar

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from scb_core.knowledge import ChunkDraft, SourceLocation

from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
)
from scb_worker.processing.limits import ProcessingLimits


class TabularRenderer:
    """Turns spreadsheet-like rows into retrievable text.

    The first non-empty row is the header. Rows are grouped until a chunk
    holds about `CHUNK_CHARS` characters (roughly 400 tokens), so each chunk
    stays inside the embedding model's window.
    """

    CHUNK_CHARS: ClassVar[int] = 1200
    DELIMITERS: ClassVar[str] = ",;\t|"

    def __init__(self, limits: ProcessingLimits | None = None) -> None:
        self._limits = limits or ProcessingLimits()

    def render_csv(self, data: bytes, title: str | None = None) -> list[ChunkDraft]:
        if b"\x00" in data[:8192]:
            raise CorruptSourceError("The CSV file looks binary, not text.")
        text = self._decode(data)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=self._sniff(text))
        try:
            chunks = self._chunk_rows(enumerate(reader, start=1), sheet=title)
        except csv.Error as exc:
            raise CorruptSourceError(f"The CSV file could not be read: {exc}") from exc
        if not chunks:
            raise EmptySourceError("The CSV file has no data rows.")
        return chunks

    def render_xlsx(self, data: bytes) -> list[ChunkDraft]:
        try:
            workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except InvalidFileException as exc:
            raise CorruptSourceError("The spreadsheet could not be opened.") from exc
        except Exception as exc:
            if "encrypt" in str(exc).lower() or data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                raise ProtectedSourceError("The spreadsheet is password protected.") from exc
            raise CorruptSourceError("The spreadsheet could not be opened.") from exc
        chunks: list[ChunkDraft] = []
        try:
            for sheet in workbook.worksheets:
                if sheet.sheet_state != "visible":
                    continue
                rows = sheet.iter_rows(max_col=self._limits.max_table_columns, values_only=True)
                chunks += self._chunk_rows(enumerate(rows, start=1), sheet=sheet.title)
        except Exception as exc:
            raise CorruptSourceError("The spreadsheet could not be read.") from exc
        finally:
            workbook.close()
        if not chunks:
            raise EmptySourceError("The spreadsheet has no data rows.")
        return self._renumber(chunks)

    @staticmethod
    def _decode(data: bytes) -> str:
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("latin-1")

    def _sniff(self, text: str) -> str:
        sample = text[:4096]
        try:
            return csv.Sniffer().sniff(sample, delimiters=self.DELIMITERS).delimiter
        except csv.Error:
            return ","

    def _cell(self, value: Any) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return text[: self._limits.max_cell_chars]

    def _chunk_rows(
        self, numbered_rows: Iterable[tuple[int, Iterable[Any]]], sheet: str | None
    ) -> list[ChunkDraft]:
        header: list[str] | None = None
        group: list[tuple[int, str]] = []
        chunks: list[ChunkDraft] = []
        size = 0
        seen = 0

        def flush() -> None:
            nonlocal group, size
            if group:
                chunks.append(self._make_chunk(len(chunks), sheet, group))
            group, size = [], 0

        for number, raw in numbered_rows:
            seen += 1
            if seen > self._limits.max_table_rows:
                break
            cells = [self._cell(v) for v in list(raw)[: self._limits.max_table_columns]]
            if not any(cells):
                continue
            if header is None:
                header = self._header(cells)
                continue
            line = self._row_text(header, cells)
            if not line:
                continue
            if len(line) > self.CHUNK_CHARS:
                line = line[: self.CHUNK_CHARS - 1] + "…"
            if group and (
                size + len(line) > self.CHUNK_CHARS or len(group) >= self._limits.rows_per_chunk_max
            ):
                flush()
            group.append((number, line))
            size += len(line) + 1
        flush()
        return chunks

    @staticmethod
    def _header(cells: list[str]) -> list[str]:
        names: list[str] = []
        for i, cell in enumerate(cells, start=1):
            name = cell or f"Column {i}"
            while name in names:
                name = f"{name} ({i})"
            names.append(name)
        return names

    @staticmethod
    def _row_text(header: list[str], cells: list[str]) -> str:
        parts = []
        for i, value in enumerate(cells):
            if not value:
                continue
            name = header[i] if i < len(header) else f"Column {i + 1}"
            parts.append(f"{name}: {value}")
        return "; ".join(parts)

    @staticmethod
    def _make_chunk(ordinal: int, sheet: str | None, rows: list[tuple[int, str]]) -> ChunkDraft:
        first, last = rows[0][0], rows[-1][0]
        label = f"Sheet: {sheet}" if sheet else "Table"
        title = f"{label} (rows {first}-{last})" if first != last else f"{label} (row {first})"
        text = title + "\n" + "\n".join(line for _, line in rows)
        return ChunkDraft(
            ordinal=ordinal,
            text=text,
            headings=[sheet] if sheet else [],
            location=SourceLocation(sheet=sheet, row_start=first, row_end=last),
            contextualized_text=text,
        )

    @staticmethod
    def _renumber(chunks: Iterable[ChunkDraft]) -> list[ChunkDraft]:
        numbered = list(chunks)
        for i, chunk in enumerate(numbered):
            chunk.ordinal = i
        return numbered
