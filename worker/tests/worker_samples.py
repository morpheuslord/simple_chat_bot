"""Builds small test sources in memory, so no binary fixtures live in the repo."""

from __future__ import annotations

import io
import zipfile

from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches


class SampleFiles:
    """One method per format. Each returns file bytes."""

    def text_image(self, lines: list[str], size: tuple[int, int] = (900, 300)) -> bytes:
        """A PNG with big, clean text that OCR can read."""
        image = Image.new("RGB", size, "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=44)
        for i, line in enumerate(lines):
            draw.text((30, 30 + i * 70), line, fill="black", font=font)
        return self._save(image, "PNG")

    def photo_like_image(self) -> bytes:
        """A figure with shapes only and no text."""
        image = Image.new("RGB", (400, 300), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((40, 40, 200, 160), outline="blue", width=6)
        draw.ellipse((220, 120, 360, 260), fill="red")
        return self._save(image, "PNG")

    def image_as(self, fmt: str, lines: list[str]) -> bytes:
        image = Image.open(io.BytesIO(self.text_image(lines))).convert("RGB")
        return self._save(image, fmt)

    def scanned_pdf(self, lines: list[str], pages: int = 1) -> bytes:
        """A PDF that is only pictures of text (no text layer)."""
        image = Image.open(io.BytesIO(self.text_image(lines, (1200, 500)))).convert("RGB")
        buffer = io.BytesIO()
        image.save(
            buffer,
            format="PDF",
            resolution=100.0,
            save_all=True,
            append_images=[image] * (pages - 1),
        )
        return buffer.getvalue()

    def text_pdf(self, lines: list[str]) -> bytes:
        """A one-page PDF with a real text layer, written by hand."""
        stream = (
            "BT /F1 18 Tf 72 720 Td 24 TL "
            + " ".join(f"({line.replace('(', '[').replace(')', ']')}) Tj T*" for line in lines)
            + " ET"
        )
        objects = [
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        out = io.BytesIO()
        out.write(b"%PDF-1.4\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(out.tell())
            out.write(f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1"))
        xref = out.tell()
        out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
        for offset in offsets:
            out.write(f"{offset:010d} 00000 n \n".encode())
        trailer = f"<< /Size {len(objects) + 1} /Root 1 0 R >>"
        out.write(f"trailer\n{trailer}\nstartxref\n{xref}\n%%EOF\n".encode())
        return out.getvalue()

    def mixed_pdf(self, text_lines: list[str], scanned_lines: list[str]) -> bytes:
        """Page 1 has a real text layer, page 2 is only a picture of text."""
        import pypdfium2 as pdfium  # type: ignore[import-untyped]

        merged = pdfium.PdfDocument.new()
        for part in (self.text_pdf(text_lines), self.scanned_pdf(scanned_lines)):
            merged.import_pages(pdfium.PdfDocument(part))
        buffer = io.BytesIO()
        merged.save(buffer)
        return buffer.getvalue()

    def encrypted_pdf(self) -> bytes:
        """Looks like a password-protected PDF (has an /Encrypt entry)."""
        return self.text_pdf(["secret"]).replace(
            b"/Root 1 0 R", b"/Root 1 0 R /Encrypt << /Filter /Standard /V 1 /R 2 >>"
        )

    def docx(self, with_image: bool = False) -> bytes:
        doc = Document()
        doc.add_heading("Shipping Policy", level=1)
        doc.add_paragraph("We ship orders within two business days of payment.")
        doc.add_heading("Returns", level=2)
        doc.add_paragraph("Items can be returned within thirty days for a full refund.")
        table = doc.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Region", "Days"
        table.rows[1].cells[0].text, table.rows[1].cells[1].text = "Europe", "5"
        if with_image:
            doc.add_picture(io.BytesIO(self.text_image(["Figure ONE", "Warehouse map"])))
            doc.add_paragraph("Figure 1: Warehouse map")
        buffer = io.BytesIO()
        doc.save(buffer)
        return buffer.getvalue()

    def pptx(self) -> bytes:
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = "Quarterly Roadmap"
        slide.placeholders[1].text = "Launch the mobile app in March"
        notes = deck.slides.add_slide(deck.slide_layouts[5])
        notes.shapes.title.text = "Pricing"
        box = notes.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
        box.text_frame.text = "The starter plan costs twenty dollars a month"
        buffer = io.BytesIO()
        deck.save(buffer)
        return buffer.getvalue()

    def xlsx(self) -> bytes:
        book = Workbook()
        first = book.active
        assert first is not None
        first.title = "Products"
        first.append(["Name", "Price", "Stock"])
        first.append(["Widget", 9.5, 12])
        first.append(["Gadget", 19, 0])
        second = book.create_sheet("Hours")
        second.append(["Day", "Open"])
        second.append(["Monday", "9am"])
        hidden = book.create_sheet("Secret")
        hidden.append(["Key", "Value"])
        hidden.append(["a", "b"])
        hidden.sheet_state = "hidden"
        buffer = io.BytesIO()
        book.save(buffer)
        return buffer.getvalue()

    def csv(self, rows: int = 3, delimiter: str = ",") -> bytes:
        lines = [delimiter.join(["Name", "City", "Plan"])]
        lines += [delimiter.join([f"Person {i}", f"City {i}", "pro"]) for i in range(rows)]
        return "\n".join(lines).encode()

    def markdown(self) -> bytes:
        return (
            b"# Guide\n\nWelcome to the guide.\n\n## Setup\n\nInstall the app and sign in.\n\n"
            b"- step one\n- step two\n"
        )

    def html(self, title: str = "Support Center", body: str = "") -> bytes:
        body = body or (
            "<h1>Help</h1><p>Our support team answers within one day.</p>"
            "<h2>Contact</h2><p>Write to the help desk anytime.</p>"
        )
        return f"<html><head><title>{title}</title></head><body>{body}</body></html>".encode()

    def zip_bomb_docx(self) -> bytes:
        """A valid-looking docx whose main part expands about 1000x."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr("word/document.xml", b"A" * 30_000_000)
        return buffer.getvalue()

    @staticmethod
    def _save(image: Image.Image, fmt: str) -> bytes:
        buffer = io.BytesIO()
        image.save(buffer, format=fmt)
        return buffer.getvalue()
