# OCR and images

## OCR

OCR runs in the worker with **RapidOCR on CPU** (ONNX Runtime), inside Docling (pinned to 2.157.0). Models are baked into the image at build time (`scb-worker download-models`), so the worker runs fully offline. Torch is the CPU-only build.

| Input | OCR |
|---|---|
| PDF with real text | Not needed. Text layer is used. |
| Scanned PDF | Full-page OCR |
| PDF mixing both | Decided page by page (below) |
| PNG, JPG, WEBP, TIFF | Full-page OCR |
| Figures inside documents | OCR text kept on the knowledge image |

### Which PDF pages are OCR'd

Before conversion the worker reads each page's text layer with pypdfium2 and OCRs the page (RapidOCR, full page) when:

- it has fewer than 40 characters,
- more than 25% of its characters are broken glyphs (`U+FFFD`, private-use characters, `(cid:NN)` codes),
- fewer than half of its tokens are words or numbers, or
- pictures cover more than half the page and it has under 200 characters (a scan with a thin invisible layer).

Every other page keeps its text layer, which is faster and more exact than OCR. Docling cannot mix OCR modes in one pass, so runs of consecutive pages are converted separately and joined in page order. Docling's own broken-text-layer check (`replace_broken_text_layer`) stays on as a backstop. When only some pages were OCR'd, the source shows a warning saying how many.

```mermaid
flowchart LR
    P["PDF page"] --> T{"Text layer usable?"}
    T -->|yes| K["Keep text layer"]
    T -->|"empty, garbled or a scan"| O["Full-page OCR"]
    K --> D["Docling document, in page order"]
    O --> D
```

OCR on a small ARM board is slow. `WORKER_THREADS` caps the threads OCR uses, so a long scan runs for minutes without taking every CPU from the API.

### How long conversion may take

`WORKER_DOCUMENT_TIMEOUT_S` (default `1200`, 20 minutes) is the time Docling may spend converting one document. For a PDF that mixes text pages and scanned pages, it covers **every pass together**, not each pass. The clock starts when conversion starts, so time spent waiting behind another document does not count. Each pass gets only what is left as Docling's own limit, so Docling stops at the deadline instead of finishing work that would be thrown away.

When the time runs out the source is marked `failed` with a message like:

> Converting this file took longer than the 20-minute limit on this server, so it was stopped. Split it into smaller files, or ask whoever runs the server to raise WORKER_DOCUMENT_TIMEOUT_S (now 1200 seconds).

A document that runs out of time is never kept half-converted. Docling would return the pages it finished, with OCR and tables cut off on the pages it was working on, and the bot would quietly not know the rest. So the source fails, and you can split the file or raise the limit.

| Setting | Default | Rule |
|---|---|---|
| `WORKER_DOCUMENT_TIMEOUT_S` | `1200` | Greater than 0, and at most 75% of `WORKER_JOB_TIMEOUT_S`, so chunking, screening and embedding still fit in the job. The worker refuses to start otherwise. |
| `WORKER_JOB_TIMEOUT_S` | `1800` | Hard limit for the whole job. Raise it with `WORKER_DOCUMENT_TIMEOUT_S`. |

For example, to allow 45 minutes of conversion set `WORKER_DOCUMENT_TIMEOUT_S=2700` and `WORKER_JOB_TIMEOUT_S=3600`.

The worker logs one line per Docling pass, so `docker logs` shows which pass was slow:

```text
INFO Docling pass: pages 1-40, full-page OCR on, 655.2 s (limit 1200.0 s), success
INFO Docling pass: pages 41-120, full-page OCR off, 98.7 s (limit 544.8 s), success
```

Full-page OCR passes are the slow ones. A 100-page scan on a small CPU-only server can take most of the default. If scanned PDFs keep hitting the limit, split them, raise both settings, or give the worker more CPUs and raise `WORKER_THREADS`.

!!! tip "Improve OCR quality"
    Use 300 dpi scans, upright pages, good contrast. Avoid photos taken at an angle. For important documents, ask for the original digital file.

## Images become knowledge images

Every figure in a document (at least 48 px on a side), every uploaded image, and, when `WORKER_PAGE_IMAGES=true`, every PDF page that has text (rendered as a JPEG, scale 1.5, at most 1,000 px wide, at most 50 pages) is stored as a **knowledge image**, up to 200 per source. Each has a kind: `figure`, `page` or `upload`. A page image is linked to the chunks on that page, its caption is "Page N", and its OCR text is that page's text, so screening sees what the picture shows. This lets an answer show the page it came from. Like every image, page images start held, so with the setting on a PDF always lands in `needs_review` until its pages are approved or excluded. That is why it is off by default.

Every knowledge image has:

- a caption (if the document has one)
- the OCR text (for a figure, the text Docling found inside its area. For an uploaded image, all the text in it)
- its source, page and position
- links to the two chunks nearest to it in reading order (on the same page when pages exist)

```mermaid
flowchart LR
    DOC["Document"] --> FIG["Figure"]
    FIG --> KI["Knowledge image<br/>caption, OCR text, location"]
    DOC --> CH["Nearby chunk"]
    KI <-->|"chunk_images"| CH
    KI --> ST["state: held at first"]
```

## How images reach visitors

An image is shown **only** when:

1. it is `approved`, and
2. it is linked to a passage the answer **cited**.

The model cannot pick an arbitrary image. The output validator rejects image IDs that are not linked to cited passages. See [Images and signed media](../flows/images.md).

## Why images start held

Screenshots and diagrams often reveal things text screening cannot see: internal URLs, admin consoles, hostnames in a terminal, customer names. So **every** image starts `held` and a human approves it. The OCR text is still screened and its reasons are shown, but a clean scan does not release an image. Do not skip this.

## What is not done in 0.1.0

The platform does not generate AI descriptions of images. Searchability relies on captions, OCR text and the surrounding chunks. Write captions in your documents. A figure's caption is shown with the image under the answer.

## Image checklist

- [ ] Remove or blur internal URLs, tokens, usernames, customer data
- [ ] Give each figure a caption in the source document
- [ ] Prefer clean diagrams over raw screenshots
- [ ] Approve images one at a time, looking at each
