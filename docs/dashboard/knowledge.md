# Knowledge

Manage what each bot knows. Pick a bot, then use these areas.

```mermaid
flowchart LR
    S["Sources<br/>status and counts"] --> B["Chunk and image browser"]
    S --> R["Review queue"]
    B --> T["Test a question"]
    R --> T
```

## Sources

Add:

- **Files**: drag and drop up to 10 files at once, each up to 1 GB. The dashboard sends them one at a time and shows which file is uploading; if one is refused, the files before it are already queued. Each upload is kept as a `source_file` media row of the bot and handed to the worker.
- **URL**: a single page.
- **Crawl**: from a start URL.

| Crawl setting | Range | Default meaning |
|---|---|---|
| `max_depth` | 0 to 5 | How many links deep from the start page |
| `max_pages` | 1 to 500 | Page budget |
| `use_sitemap` | on/off | Also read the sitemap |
| `recrawl_every_hours` | number or off | Schedule re-crawls |

Each source row shows live status (`queued`, `converting`, `ocr`, `screening`, `embedding`, `ready`, `needs_review`, `failed`), the failure reason if any, last ingested time, and counts: chunks, held, excluded, images.

Row actions: **Re-ingest** (puts the source back to `queued` and hands it to the worker), **Delete** (removes its chunks, images and the stored upload too).

## Chunk and image browser

Filter by state (`approved`, `held`, `excluded`), by source, and (for chunks) by text. For each chunk you see the text, headings, location (page or sheet), screening reasons and linked images. You can change any item's state, including re-including an excluded one.

## Review queue

Held items, oldest first, with the reason each was held. Approve or exclude one by one, or select many (up to 500 per action). **Every image starts held**, so expect to review them after the first ingestion. After a decision the bot's topic summary is rebuilt from the approved chunks.

!!! tip "Review images properly"
    A screenshot can show an internal URL, a console, or a configuration. Text screening cannot see those. Look at every image before approving.

See [Screening and review queue](../knowledge/screening.md).

## Test a question

Type a question to see exactly what the bot would retrieve: passages with their fused score and their vector and full-text ranks, plus the images linked to them. It runs the bot's own retriever (the same one the answer pipeline uses), so only `approved` items appear, exactly as the bot would see them. A rank of none means the passage was not in that list (for example it matched the full-text search but not the vector search). A tag says why each passage is there: `search`, `search + section` (the hit is sent with its whole heading section), or `graph: entity` / `graph: link` with the name or link words that brought it in (see [Knowledge graph](../knowledge/ontology.md)). **Context sent with it** opens the section or neighbouring text the answer model gets. No model is called. Use this to check whether a missing answer is a knowledge gap or a retrieval problem, before spending any model tokens.

## Typical flow

```mermaid
sequenceDiagram
    actor A as Admin
    participant D as Dashboard
    participant W as Worker
    A->>D: Upload handbook.pdf
    D-->>A: Source queued
    W-->>D: converting, ocr, screening, embedding
    D-->>A: needs_review (3 held)
    A->>D: Open review queue
    A->>D: Approve 2, exclude 1
    D-->>A: Source ready
    A->>D: Test a question
    D-->>A: Passages and images
```
