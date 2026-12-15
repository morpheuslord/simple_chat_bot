# Ingestion

How a file, a URL or a crawl becomes searchable knowledge.

```mermaid
sequenceDiagram
    autonumber
    actor A as Admin
    participant D as Dashboard
    participant API as api-admin
    participant R as Redis queue
    participant W as Worker
    participant M as Media folder
    participant DB as Postgres
    A->>D: Upload files or add a URL or crawl
    D->>API: POST /bots/{id}/sources/files or /urls
    API->>API: Check extension, file signature, size
    API->>M: Store the upload under MEDIA_DIR
    API->>DB: INSERT media (kind source_file) and knowledge_sources (settings.media_id)
    API->>R: IngestionQueue.enqueue_source (status queued)
    API-->>D: 202 Source
    W->>R: Take job
    opt URL or crawl
        W->>W: Fetch pages (robots, same host, depth and page limits, no private addresses)
        W->>W: Decode with the page's charset, strip boilerplate, keep main content,<br/>links, title, description, JSON-LD; drop blocks repeated across the crawl
    end
    W->>DB: status converting
    opt PDF
        W->>W: Judge each page's text layer (pypdfium2)
    end
    W->>W: Docling convert (layout, tables, figures)
    opt pages with no usable text, or an image
        W->>DB: status ocr
        W->>W: RapidOCR on CPU, full page, only for those pages
    end
    W->>M: Save figures and rendered PDF pages as media files
    W->>W: Section-aware chunking with overlap, plus a context line per chunk
    W->>DB: status screening
    W->>W: SensitivityScanner on chunks and image text, plus the bot's restricted topics and patterns
    W->>DB: status embedding
    W->>W: bge-small embeddings, 384 dimensions
    W->>DB: Replace the source's chunks and images in one transaction<br/>(chunks approved or held, images always held)
    W->>W: Refresh bot topic summary (extractive, no model)
    alt any chunk held, or the source has images
        W->>DB: status needs_review
    else everything approved
        W->>DB: status ready
    end
```

## States of a source

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> converting
    converting --> ocr: scanned or image
    converting --> screening: text found
    ocr --> screening
    screening --> embedding
    embedding --> ready: nothing held and no images
    embedding --> needs_review: a chunk was flagged, or the source has images
    needs_review --> ready: admin resolves all held items
    converting --> failed
    ocr --> failed
    screening --> failed
    embedding --> failed
    failed --> queued: re-ingest or retry
    ready --> queued: re-ingest
    needs_review --> queued: re-ingest
```

Every status is visible in the dashboard's Knowledge page. A failed source shows its reason.

## What happens at each stage

| Stage | Details |
|---|---|
| Intake | Extension must be allowed **and** the file signature must agree (PDF `%PDF`, images by magic bytes, OOXML must be a ZIP with expected parts, text types valid UTF-8 without NUL bytes). SVG and executables are refused. The API stores the file under `MEDIA_DIR` as a `source_file` media row, and the worker re-checks it (see the limits below). |
| Fetch (web) | Own crawler. Same host only, max depth and pages, optional sitemap, respects `robots.txt`, blocks private and internal addresses on every redirect hop. The text encoding comes from a byte-order mark, the HTTP `charset`, then `<meta charset>`, then detection; valid UTF-8 wins over a declared Latin-1. See [Web crawler](../knowledge/crawler.md). |
| Clean (web and HTML files) | `HtmlExtractor` removes scripts, styles, forms, `nav`, `menu`, `footer`, `header` and `aside` outside the main content, `role` navigation/banner/contentinfo/search/dialog, menus, cookie banners, skip links and hidden elements, then keeps `<main>` or a lone `<article>` when it holds real text. If clean-up leaves almost nothing, the whole body is used and the source gets a warning. Links become absolute (honouring `<base href>`), and a space is added where a block or a bold label met the next words. Before cleaning it records the title, meta description, canonical URL, JSON-LD and every link with its anchor text (menus included), stored on the source as link data, not chunks. In a crawl of 3 or more pages, any paragraph, list item or cell found on at least 3 pages **and** 30% of pages is dropped (years are ignored when comparing, headings are kept). JSON-LD `FAQPage` answers not already on the page become question-and-answer chunks. |
| Convert | Docling, in process, models baked into the image (offline). Keeps headings, page numbers, tables as structured text, and sheet names. CSV and XLSX rows become `Column: value; ...` text with table or sheet name. |
| OCR | RapidOCR on CPU, decided page by page for PDFs: a page is OCR'd when its text layer has under 40 characters, more than 25% broken glyphs (`U+FFFD`, private-use, `(cid:`), under half real words, or is mostly picture with little text. Other pages keep their text layer. Images are always OCR'd. |
| Figures and pages | Every figure becomes a knowledge image with caption, OCR text, page and position, and links to neighbouring chunks. Each PDF page that has chunks is also rendered as a JPEG (scale 1.5, at most 1,000 px wide, at most 50 per source) and stored as a `page` image linked to that page's chunks. |
| Chunk | Section-aware, sized with the embedding model's tokenizer: about 400 tokens of text, a new chunk at every heading, about 15% overlap between chunks of the same section, and pieces under 60 tokens merged into a neighbour under the same parent heading. Passages that are mostly link words are dropped, and no chunk is only a heading. Each chunk gets a context line, `Title > Section > Subsection (page 3 or host/path)`, which is embedded and full-text searched with the text (`contextualized_text` stays within 512 tokens). No section text is stored: the answer side builds a chunk's section at question time from the chunks approved at that moment. Links inside a chunk are kept on it as `[{url, text}]`. |
| Model context (optional) | "Contextual retrieval": a model writes one or two sentences that situate each chunk in its page or section, added to the context line before embedding. It runs after screening: flagged chunks get no call and their text is never part of the section or page shown for another chunk, and each sentence is screened too (one that trips the scanner holds its chunk). Off by default (`WORKER_CONTEXTUAL_RETRIEVAL`), capped per source, and no model is wired to the worker yet, so nothing is sent anywhere. |
| Screen | The same `SensitivityScanner` rules as the grounding check, plus the bot's restricted topics and patterns. No model is called. A flagged chunk becomes `held`. Every image becomes `held`, flagged or not. |
| Knowledge graph | After screening, `OntologyExtractor` builds the source's slice of the [knowledge graph](../knowledge/ontology.md) from page titles, same-site links and anchor text, headings, JSON-LD and repeated terms or acronyms: pages, entities, mentions and relations, no model called. A failure here leaves the source without a graph and adds a warning. Optional model relations are off (`WORKER_LLM_RELATIONS`). |
| Embed | Local `BAAI/bge-small-en-v1.5`, 384 dimensions. |
| Summarise | Rebuilds the bot's topic summary used in the answer call. It is extractive: the top-level headings in order of first appearance and the most frequent terms of the approved chunks, at most 1,500 characters. No model is called. It is also rebuilt after every review decision. |

## Resource limits

`WORKER_THREADS` caps the threads the embedding and OCR models use, which keeps a large scanned PDF from taking every CPU. The default compose file sets no memory limit on the worker, so leave headroom on the host for large files. On small ARM boards, OCR is slow. Expect minutes per large scanned document.

| Limit | Value |
|---|---|
| File size | 1 GB (the worker needs free memory comfortably above the file size) |
| Pages per document | 300 |
| Time converting one document | 1,200 s plus 6 s per PDF page, at most 2,700 s (`WORKER_DOCUMENT_TIMEOUT_S`, `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S`), then the source is `failed` |
| Time for one whole job | 3,600 s (`WORKER_JOB_TIMEOUT_S`), then the source is `failed` |
| Office files (DOCX, PPTX, XLSX) | at most 5,000 parts, 2 GB unpacked, and no more than 200 times the packed size |
| Images | at most 60 million pixels, 200 images per source (figures and page images together), figures under 48 px on a side are ignored, at most 50 rendered PDF pages |
| Tables (CSV, XLSX) | 200,000 rows, 500 columns, 2,000 characters per cell, at most 50 rows per chunk |
| Chunk size | about 400 tokens of text; with its context line at most 512 tokens |
| Web pages | 300 links and 20 JSON-LD blocks (100 KB each) kept per page |
| Knowledge graph | 500 entities, 2,000 relations and 2,000 page links per source |

Legacy `.doc`, `.xls` and `.ppt` files fail with a message that says to save them in the current format.

## Queue, retries and recovery

Jobs travel through a reliable Redis queue (keys `ingest:*`, see [Redis keyspace](../architecture/redis-keyspace.md)):

- A job is only a source id. Queueing the same source twice has no effect while it is waiting.
- A worker **claims** a job for 300 seconds (the visibility timeout) and extends the claim every 60 seconds while the job runs. If the worker dies, the claim expires and another claim picks the job up again.
- An unexpected crash puts the job back and counts an attempt. After **3 attempts** the id goes to a dead-letter list and the source is marked `failed` with "Ingestion kept failing and was stopped. The file may be too large or damaged."
- A problem with the source itself (corrupt, password-protected, too large, blocked URL) is not retried. The source is marked `failed` with a reason an admin can read, and the old chunks stay in place until a later ingestion succeeds.
- On shutdown (`SIGTERM`) the worker stops claiming and gives running jobs 25 seconds. A job cut off by shutdown goes back to `queued`.
- Each ingestion replaces the source's chunks and images in one transaction, so a failed run never leaves a half-indexed source.

Scheduled work shares the same process: every 5 minutes the worker queues URL and crawl sources whose `recrawl_every_hours` has passed (sources in `ready`, `needs_review` or `failed`), and every hour it runs the [retention cleanup](../operations/retention.md).

## The review queue

```mermaid
flowchart LR
    H["Held chunk or image<br/>with reasons"] --> A{"Admin decision"}
    A -->|approve| AP["approved<br/>visible to the bot"]
    A -->|exclude| EX["excluded"]
    EX -.->|"re-include"| AP
```

Decisions can be made in bulk (up to 500 items per call). See [Screening and review queue](../knowledge/screening.md).

## Re-ingest and delete

- **Re-ingest** puts the source back to `queued` and rebuilds its chunks and images. Decisions on content that comes back identical are kept (chunks by text, images by bytes); anything new follows the normal rules. Sources ingested before this pipeline change need a re-ingest to get context lines, links and page images.
- **Delete** removes the source with its chunks, images and stored upload.
- Crawls can be scheduled with `recrawl_every_hours`.
