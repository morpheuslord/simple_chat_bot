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
    end
    W->>DB: status converting
    W->>W: Docling convert (layout, tables, figures)
    opt scanned PDF or image
        W->>DB: status ocr
        W->>W: RapidOCR on CPU
    end
    W->>M: Save figures as media files
    W->>W: Hybrid chunking, token-aware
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
| Fetch (web) | Own crawler. Same host only, max depth and pages, optional sitemap, respects `robots.txt`, blocks private and internal addresses on every redirect hop. See [Web crawler](../knowledge/crawler.md). |
| Convert | Docling, in process, models baked into the image (offline). Keeps headings, page numbers, tables as structured text, and sheet names. CSV and XLSX rows become `Column: value; ...` text with table or sheet name. |
| OCR | RapidOCR on CPU. Full-page OCR for scanned PDFs and images. |
| Figures | Every figure becomes a knowledge image with caption, OCR text, page and position, and links to neighbouring chunks. |
| Chunk | Docling's hybrid chunker, token-aware with the embedding model's tokenizer, at most 512 tokens per chunk. Headings and captions kept as context. |
| Screen | The same `SensitivityScanner` rules as the grounding check, plus the bot's restricted topics and patterns. No model is called. A flagged chunk becomes `held`. Every image becomes `held`, flagged or not. |
| Embed | Local `BAAI/bge-small-en-v1.5`, 384 dimensions. |
| Summarise | Rebuilds the bot's topic summary used in the answer call. It is extractive: the top-level headings in order of first appearance and the most frequent terms of the approved chunks, at most 1,500 characters. No model is called. It is also rebuilt after every review decision. |

## Resource limits

The worker runs with CPU thread and memory limits (`WORKER_THREADS`, `WORKER_CPUS`, `WORKER_MEMORY`) and a 2 GB `/tmp`, so a large scanned PDF cannot starve the API. On small ARM boards, OCR is slow. Expect minutes per large scanned document.

| Limit | Value |
|---|---|
| File size | 1 GB (needs `WORKER_MEMORY` comfortably above the file size) |
| Pages per document | 300 |
| Time converting one document | 600 s |
| Time for one whole job | 1,800 s (`WORKER_JOB_TIMEOUT_S`), then the source is `failed` |
| Office files (DOCX, PPTX, XLSX) | at most 5,000 parts, 2 GB unpacked, and no more than 200 times the packed size |
| Images | at most 60 million pixels, 200 figures per source, figures under 48 px on a side are ignored |
| Tables (CSV, XLSX) | 200,000 rows, 500 columns, 2,000 characters per cell, at most 50 rows per chunk |
| Chunk size | 512 tokens |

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

- **Re-ingest** puts the source back to `queued` and rebuilds its chunks and images. Decisions you made on held items are not kept, because the items are new.
- **Delete** removes the source with its chunks, images and stored upload.
- Crawls can be scheduled with `recrawl_every_hours`.
