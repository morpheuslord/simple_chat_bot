# Supported formats

| Format | Extensions | How it is handled |
|---|---|---|
| PDF (text or scanned) | `.pdf` | Docling layout and tables. Scanned pages get full-page OCR. |
| Word | `.docx` | Headings, lists, tables. Embedded figures extracted. |
| PowerPoint | `.pptx` | Slide text, notes, figures. |
| Excel | `.xlsx` | Each sheet. Rows become `Column: value; ...` text with the sheet name. |
| CSV | `.csv` | Same row-to-text conversion with the table name. |
| Plain text | `.txt` | Chunked as is. Must be valid UTF-8 with no NUL bytes. |
| Markdown | `.md` | Headings kept as context. |
| HTML | `.html` | Converted by Docling. |
| Images | `.png`, `.jpg`, `.jpeg`, `.webp`, `.tif`, `.tiff` | OCR text becomes searchable. The image is stored as a knowledge image (held until reviewed). |
| Web pages | URL or crawl | Fetched by our crawler, converted by Docling. |

## Not supported in 0.1.0

| Format | Why | What to do |
|---|---|---|
| `.doc`, `.xls`, `.ppt` (legacy binary Office) | Needs LibreOffice, which makes the image very large. The worker fails them with a message that names the format to save as | Save as `.docx`, `.xlsx`, `.pptx` |
| SVG | Can carry script | Export to PNG |
| Executables, archives | Not knowledge | |
| Password-protected or encrypted files | Cannot be read. The source fails with "password protected" | Remove the password first |

## Limits and intake checks

- **1 GB per file**, up to 10 files per upload. The worker applies further caps while converting (300 pages, 2 GB unpacked for Office files, table size limits). The worker holds one file in memory while converting it, so leave enough free memory on the host if you ingest files close to 1 GB. See [Ingestion](../flows/ingestion.md#resource-limits).
- The extension must be allowed **and** the file signature must agree: `%PDF` for PDF, magic bytes for images, a ZIP with the expected parts for Office files, valid UTF-8 for text types.
- Stored file names are random. The original name is kept only as metadata.
- A mismatch returns `415 unsupported_media_type`. A file over the limit returns `413`.

```mermaid
flowchart TD
    U["Upload"] --> E{"Extension allowed?"}
    E -->|no| R1["415"]
    E -->|yes| S{"Signature matches?"}
    S -->|no| R1
    S -->|yes| Z{"1 GB or less?"}
    Z -->|no| R2["413"]
    Z -->|yes| Q["Queued for ingestion"]
```

## Hostile and broken files

The ingestion pipeline is tested against empty, corrupt, huge, password-protected and zip-bomb-like files. A source that cannot be processed ends as `failed` with a reason and does not affect other sources.

## Tips per format

- **PDF:** prefer the original text PDF over a scan of it. Text is more accurate than OCR.
- **PowerPoint:** slides are short on context. Add speaker notes, or write a short FAQ document alongside.
- **Excel and CSV:** one table per sheet, with clear column names. The column names become part of every row's text.
- **Web:** crawl your public documentation, not your whole marketing site.
