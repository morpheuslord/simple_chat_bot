"""Fast tests that need no models: tabular rendering and source validation."""

from __future__ import annotations

import io
import itertools
from collections.abc import Callable

import pytest
from openpyxl import Workbook
from scb_worker.processing import ProcessingLimits, SourceConverter, SourceFormat, TabularRenderer
from scb_worker.processing.errors import (
    CorruptSourceError,
    EmptySourceError,
    ProtectedSourceError,
    SourceTooLargeError,
    UnsupportedFormatError,
)
from worker_samples import SampleFiles


@pytest.fixture(scope="module")
def samples() -> SampleFiles:
    return SampleFiles()


@pytest.fixture
def renderer() -> TabularRenderer:
    return TabularRenderer()


class TestTabularCsv:
    def test_rows_become_column_value_text(
        self, renderer: TabularRenderer, samples: SampleFiles
    ) -> None:
        [chunk] = renderer.render_csv(samples.csv(2), title="people.csv")
        assert "Name: Person 0; City: City 0; Plan: pro" in chunk.text
        assert chunk.text.startswith("Sheet: people.csv (rows 2-3)")
        assert chunk.location.row_start == 2 and chunk.location.row_end == 3
        assert chunk.contextualized_text == chunk.text

    @pytest.mark.parametrize("delimiter", [";", "\t", "|"])
    def test_other_delimiters(
        self, renderer: TabularRenderer, samples: SampleFiles, delimiter: str
    ) -> None:
        [chunk] = renderer.render_csv(samples.csv(2, delimiter))
        assert "City: City 1" in chunk.text

    def test_row_groups_split_large_tables(
        self, renderer: TabularRenderer, samples: SampleFiles
    ) -> None:
        chunks = renderer.render_csv(samples.csv(500))
        assert len(chunks) > 3
        assert [c.ordinal for c in chunks] == list(range(len(chunks)))
        assert all(len(c.text) < TabularRenderer.CHUNK_CHARS + 200 for c in chunks)
        # row ranges are contiguous and cover every data row
        assert chunks[0].location.row_start == 2
        assert chunks[-1].location.row_end == 501
        for a, b in itertools.pairwise(chunks):
            assert b.location.row_start == (a.location.row_end or 0) + 1

    def test_rows_per_chunk_cap(self, samples: SampleFiles) -> None:
        small = TabularRenderer(ProcessingLimits(rows_per_chunk_max=2))
        assert len(small.render_csv(samples.csv(5))) == 3

    def test_blank_header_cells_and_ragged_rows(self, renderer: TabularRenderer) -> None:
        [chunk] = renderer.render_csv(b"A,,A\n1,2,3,4\n5\n")
        assert "A: 1; Column 2: 2; A (3): 3; Column 4: 4" in chunk.text
        assert "A: 5" in chunk.text

    def test_empty_and_blank_rows_skipped(self, renderer: TabularRenderer) -> None:
        [chunk] = renderer.render_csv(b"\n\nA,B\n\n,\n1,2\n")
        assert chunk.text.count("A: ") == 1

    @pytest.mark.parametrize("data", [b"", b"\n\n", b"Only,Header\n", b",,,\n,,,\n"])
    def test_no_data_rows(self, renderer: TabularRenderer, data: bytes) -> None:
        with pytest.raises(EmptySourceError):
            renderer.render_csv(data)

    def test_binary_content_rejected(self, renderer: TabularRenderer) -> None:
        with pytest.raises(CorruptSourceError):
            renderer.render_csv(b"A,B\n1,\x00\x01\x02\n")

    def test_latin1_and_bom(self, renderer: TabularRenderer) -> None:
        [chunk] = renderer.render_csv("﻿Name,City\nJosé,Málaga\n".encode())
        assert "Name: José" in chunk.text
        [chunk] = renderer.render_csv("Name,City\nJosé,Málaga\n".encode("latin-1"))
        assert "City: Málaga" in chunk.text

    def test_giant_cell_and_field_limit(self, renderer: TabularRenderer) -> None:
        with pytest.raises(CorruptSourceError):
            renderer.render_csv(b"A\n" + b"x" * 200_000 + b"\n")

    def test_long_cells_are_truncated(self) -> None:
        limits = ProcessingLimits(max_cell_chars=50)
        [chunk] = TabularRenderer(limits).render_csv(b"A\n" + b"y" * 100_000 + b"\n")
        assert len(chunk.text) < 200

    def test_row_cap(self) -> None:
        limits = ProcessingLimits(max_table_rows=10)
        chunks = TabularRenderer(limits).render_csv(b"A\n" + b"1\n" * 1000)
        assert chunks[-1].location.row_end is not None and chunks[-1].location.row_end <= 10

    def test_formula_like_and_unicode_cells_are_plain_text(self, renderer: TabularRenderer) -> None:
        [chunk] = renderer.render_csv('A,B\n"=1+1","日本語 ‮"\n'.encode())
        assert "A: =1+1" in chunk.text


class TestTabularXlsx:
    def test_sheets_become_separate_chunks(
        self, renderer: TabularRenderer, samples: SampleFiles
    ) -> None:
        chunks = renderer.render_xlsx(samples.xlsx())
        assert [c.location.sheet for c in chunks] == ["Products", "Hours"]
        assert "Name: Widget; Price: 9.5; Stock: 12" in chunks[0].text
        assert chunks[0].text.startswith("Sheet: Products (rows 2-3)")
        assert [c.ordinal for c in chunks] == [0, 1]

    def test_hidden_sheets_skipped(self, renderer: TabularRenderer, samples: SampleFiles) -> None:
        text = "\n".join(c.text for c in renderer.render_xlsx(samples.xlsx()))
        assert "Secret" not in text

    def test_empty_workbook(self, renderer: TabularRenderer) -> None:
        buffer = io.BytesIO()
        Workbook().save(buffer)
        with pytest.raises(EmptySourceError):
            renderer.render_xlsx(buffer.getvalue())

    def test_not_a_workbook(self, renderer: TabularRenderer) -> None:
        with pytest.raises(CorruptSourceError):
            renderer.render_xlsx(b"this is not a zip")

    def test_encrypted_workbook_signature(self, renderer: TabularRenderer) -> None:
        with pytest.raises(ProtectedSourceError):
            renderer.render_xlsx(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)

    def test_dates_numbers_and_none(self, renderer: TabularRenderer) -> None:
        import datetime

        book = Workbook()
        sheet = book.active
        assert sheet is not None
        sheet.append(["When", "Amount", "Note"])
        sheet.append([datetime.date(2026, 1, 2), 3.5, None])
        buffer = io.BytesIO()
        book.save(buffer)
        [chunk] = renderer.render_xlsx(buffer.getvalue())
        assert "When: 2026-01-02" in chunk.text and "Amount: 3.5" in chunk.text
        assert "Note" not in chunk.text.split("\n", 1)[1]

    def test_huge_declared_dimensions_do_not_hang(self, renderer: TabularRenderer) -> None:
        book = Workbook()
        sheet = book.active
        assert sheet is not None
        sheet.append(["A"])
        sheet.append(["x"])
        sheet["XFD1048576"] = "far away"
        buffer = io.BytesIO()
        book.save(buffer)
        small = TabularRenderer(ProcessingLimits(max_table_rows=1000, max_table_columns=10))
        chunks = small.render_xlsx(buffer.getvalue())
        assert chunks and "A: x" in chunks[0].text


class TestValidation:
    @pytest.fixture
    def converter(self) -> SourceConverter:
        return SourceConverter()

    @pytest.mark.parametrize(
        ("name", "fmt"),
        [
            ("a.pdf", SourceFormat.PDF),
            ("A.DOCX", SourceFormat.DOCX),
            ("a.pptx", SourceFormat.PPTX),
            ("a.xlsx", SourceFormat.XLSX),
            ("a.csv", SourceFormat.CSV),
            ("a.txt", SourceFormat.TXT),
            ("a.md", SourceFormat.MD),
            ("a.html", SourceFormat.HTML),
            ("a.htm", SourceFormat.HTML),
            ("a.png", SourceFormat.IMAGE),
            ("a.jpg", SourceFormat.IMAGE),
            ("a.webp", SourceFormat.IMAGE),
            ("a.tiff", SourceFormat.IMAGE),
        ],
    )
    def test_every_supported_format_is_detected(
        self, converter: SourceConverter, samples: SampleFiles, name: str, fmt: SourceFormat
    ) -> None:
        builders: dict[SourceFormat, Callable[[], bytes]] = {
            SourceFormat.PDF: lambda: samples.text_pdf(["hi"]),
            SourceFormat.DOCX: samples.docx,
            SourceFormat.PPTX: samples.pptx,
            SourceFormat.XLSX: samples.xlsx,
            SourceFormat.CSV: samples.csv,
            SourceFormat.TXT: lambda: b"plain",
            SourceFormat.MD: samples.markdown,
            SourceFormat.HTML: samples.html,
            SourceFormat.IMAGE: lambda: samples.image_as(
                {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "tiff": "TIFF"}[
                    name.rsplit(".", 1)[1]
                ],
                ["Hello"],
            ),
        }
        assert converter.detect(name, builders[fmt]()) is fmt

    @pytest.mark.parametrize("name", ["old.doc", "old.XLS", "old.ppt"])
    def test_legacy_formats_rejected_with_advice(
        self, converter: SourceConverter, name: str
    ) -> None:
        with pytest.raises(UnsupportedFormatError, match="Legacy"):
            converter.detect(name, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100)

    @pytest.mark.parametrize(
        "name", ["a.exe", "a.zip", "noext", "a.rtf", "a.odt", ".", "a.pdf.exe"]
    )
    def test_unknown_extensions(self, converter: SourceConverter, name: str) -> None:
        with pytest.raises(UnsupportedFormatError):
            converter.detect(name, b"data")

    def test_empty_file(self, converter: SourceConverter) -> None:
        with pytest.raises(EmptySourceError):
            converter.detect("a.pdf", b"")

    def test_size_cap_defaults_to_1gb(self) -> None:
        limits = ProcessingLimits()
        assert limits.max_file_bytes == 1024**3
        assert limits.max_unpacked_bytes == 2 * 1024**3

    def test_size_cap_is_enforced_at_the_byte(self) -> None:
        mb = 1024**2
        small = SourceConverter(ProcessingLimits(max_file_bytes=2 * mb))
        assert small.detect("a.txt", b"x" * (2 * mb)) is SourceFormat.TXT
        with pytest.raises(SourceTooLargeError, match="over the 2 MB limit"):
            small.detect("a.txt", b"x" * (2 * mb + 1))

    @pytest.mark.parametrize(
        ("cap", "label"),
        [
            (1024**3, "1 GB"),
            (3 * 1024**3, "3 GB"),
            (1536 * 1024**2, "1536 MB"),
            (25 * 1024**2, "25 MB"),
        ],
    )
    def test_size_message_names_the_cap(self, cap: int, label: str) -> None:
        # A bytes object that only claims to be huge, so no gigabyte is allocated.
        class Claimed(bytes):
            def __len__(self) -> int:
                return cap + 1

        with pytest.raises(SourceTooLargeError, match=f"over the {label} limit"):
            SourceConverter(ProcessingLimits(max_file_bytes=cap)).detect("a.txt", Claimed(b"x"))

    @pytest.mark.parametrize("name", ["a.pdf", "a.docx", "a.xlsx", "a.pptx", "a.png"])
    def test_garbage_with_valid_extension(self, converter: SourceConverter, name: str) -> None:
        with pytest.raises(CorruptSourceError):
            converter.detect(name, b"this is definitely not that kind of file")

    def test_pdf_extension_on_docx_bytes(
        self, converter: SourceConverter, samples: SampleFiles
    ) -> None:
        with pytest.raises(CorruptSourceError):
            converter.detect("a.pdf", samples.docx())

    def test_docx_extension_on_xlsx_bytes(
        self, converter: SourceConverter, samples: SampleFiles
    ) -> None:
        with pytest.raises(CorruptSourceError):
            converter.detect("a.docx", samples.xlsx())

    def test_zip_bomb_rejected(self, converter: SourceConverter, samples: SampleFiles) -> None:
        with pytest.raises(SourceTooLargeError, match="unsafe size"):
            converter.detect("bomb.docx", samples.zip_bomb_docx())

    def test_too_many_archive_members(self, samples: SampleFiles) -> None:
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            for i in range(30):
                archive.writestr(f"word/p{i}.xml", "x")
        strict = SourceConverter(ProcessingLimits(max_archive_members=10))
        with pytest.raises(SourceTooLargeError, match="too many parts"):
            strict.detect("a.docx", buffer.getvalue())

    def test_ole_encrypted_office_file(self, converter: SourceConverter) -> None:
        with pytest.raises(ProtectedSourceError):
            converter.detect("a.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)

    def test_binary_masquerading_as_text(self, converter: SourceConverter) -> None:
        for name in ("a.txt", "a.md", "a.html", "a.csv"):
            with pytest.raises(CorruptSourceError):
                converter.detect(name, b"abc\x00\x01\x02" * 10)

    def test_huge_pixel_image_rejected(self, samples: SampleFiles) -> None:
        tight = SourceConverter()
        tight.MAX_IMAGE_PIXELS = 100  # type: ignore[misc]
        with pytest.raises(SourceTooLargeError, match="pixels"):
            tight.detect("a.png", samples.text_image(["x"]))

    def test_unsupported_image_type(self, converter: SourceConverter) -> None:
        import PIL.Image

        buffer = io.BytesIO()
        PIL.Image.new("RGB", (20, 20)).save(buffer, format="GIF")
        with pytest.raises(UnsupportedFormatError):
            converter.detect("a.png", buffer.getvalue())
