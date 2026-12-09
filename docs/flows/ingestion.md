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
    participant M as Media volume
    participant DB as Postgres
    A->>D: Upload files or add a URL or crawl
    D->>API: POST /bots/{id}/sources/files or /urls
    API->>API: Check extension, file signature, size
    API->>M: Store upload under a random name
    API->>DB: INSERT knowledge_sources (status queued)
    API->>R: Enqueue ingestion job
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
    W->>W: SensitivityScanner on chunks and image OCR text
    W->>DB: status embedding
    W->>W: bge-small embeddings, 384 dimensions
    W->>DB: INSERT chunks and images with state approved or held
    W->>W: Refresh bot topic summary
    alt anything held
        W->>DB: status needs_review
    else all approved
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
    embedding --> ready: nothing held
    embedding --> needs_review: some items held
    needs_review --> ready: admin resolves all held items
    converting --> failed
    ocr --> failed
    screening --> failed
    embedding --> failed
    failed --> queued: re-ingest
    ready --> queued: re-ingest
    needs_review --> queued: re-ingest
```

Every status is visible in the dashboard's Knowledge page. A failed source shows its reason.

## What happens at each stage

| Stage | Details |
|---|---|
| Intake | Extension must be allowed **and** the file signature must agree (PDF `%PDF`, images by magic bytes, OOXML must be a ZIP with expected parts, text types valid UTF-8 without NUL bytes). SVG and executables are refused. Stored names are random. |
| Fetch (web) | Own crawler. Same host only, max depth and pages, optional sitemap, respects `robots.txt`, blocks private and internal addresses. |
| Convert | Docling, in process, models baked into the image (offline). Keeps headings, page numbers, tables as structured text, and sheet names. CSV and XLSX rows become `Column: value; ...` text with table or sheet name. |
| OCR | RapidOCR on CPU. Full-page OCR for scanned PDFs and images. |
| Figures | Every figure becomes a knowledge image with caption, OCR text, page and position, and links to neighbouring chunks. |
| Chunk | Docling's hybrid chunker, token-aware with the embedding model's tokenizer. Headings and captions kept as context. |
| Screen | Same rules as the grounding sensitivity scan, plus an optional cheap-model pass (on by default). Flagged items become `held`. Images start `held` by default. |
| Embed | Local `BAAI/bge-small-en-v1.5`, 384 dimensions. |
| Summarise | Refreshes the bot's topic summary used in the answer call. |

## Resource limits

The worker runs with CPU thread and memory limits (`WORKER_THREADS`, `WORKER_CPUS`, `WORKER_MEMORY`) and a 2 GB `/tmp`, so a large scanned PDF cannot starve the API. On small ARM boards, OCR is slow. Expect minutes per large scanned document.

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

- **Re-ingest** puts the source back to `queued` and rebuilds its chunks and images.
- **Delete** removes the source with its chunks and images.
- Crawls can be scheduled with `recrawl_every_hours`.
