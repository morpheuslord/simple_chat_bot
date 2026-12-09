# Knowledge

The knowledge base is everything a bot is allowed to say. If it is not in the knowledge base, the bot does not say it.

```mermaid
flowchart LR
    SRC["Source<br/>file, URL or crawl"] --> CH["Chunks<br/>text + headings + location"]
    SRC --> IMG["Images<br/>figures, uploads"]
    CH <-->|"chunk_images"| IMG
    CH --> ST{"State"}
    IMG --> ST
    ST --> AP["approved<br/>usable by the bot"]
    ST --> HE["held<br/>waiting for review"]
    ST --> EX["excluded<br/>removed by an admin"]
```

## Sources

Per bot, you add:

- **Files** (up to 25 MB each): PDF (text or scanned), DOCX, PPTX, XLSX, CSV, TXT, MD, HTML, PNG, JPG, WEBP, TIFF.
- **A single URL.**
- **A crawl** from a start URL, same host only, with a depth and page limit.

Each source goes through an ingestion job with visible status: `queued`, `converting`, `ocr`, `screening`, `embedding`, then `ready`, `needs_review` (a flagged chunk, or any image, is waiting for review) or `failed`. See [Ingestion flow](../flows/ingestion.md).

## Chunks

A source is split into **chunks**. Each chunk keeps:

- its text
- the headings above it (context for retrieval)
- its location (page number, sheet name, position)
- a state: `approved`, `held` or `excluded`
- any screening reasons
- a 384-dimension embedding and a full-text vector

Chunking is token-aware (at most 512 tokens per chunk), using the embedding model's tokenizer, and headings and captions are kept as context.

## Images

Every figure in a document and every uploaded image becomes a **knowledge image** with a caption (if any), OCR text, source, page, position, and links to the neighbouring chunks. Images are retrieved **through their linked chunks**, and their OCR text is searchable.

Every image starts **held**. Screenshots and diagrams often show things text screening misses: internal URLs, consoles, configuration. You approve them in bulk or one by one in the review queue.

## States

| State | Meaning | Visible to the bot |
|---|---|---|
| `approved` | Passed screening or approved by an admin | Yes |
| `held` | A chunk flagged by screening, or any image awaiting review | No |
| `excluded` | Removed by an admin | No |

Retrieval only ever sees `approved` items.

## Retrieval

Hybrid search in Postgres:

- vector similarity (pgvector, cosine, HNSW index)
- full-text search (`tsvector`, GIN index)
- merged with reciprocal rank fusion (30 candidates from each list, constant 60)
- filtered to the bot and to `approved` items
- top 6 passages by default

The query is the visitor's message plus the previous visitor turn, so follow-ups such as "how much does that cost?" still find the right passages.

```mermaid
flowchart LR
    Q["Query<br/>message + previous turn"] --> E["Embed query<br/>local bge-small model"]
    Q --> T["Full-text query"]
    E --> V["pgvector cosine<br/>top N"]
    T --> F["tsvector rank<br/>top N"]
    V --> RRF["Reciprocal rank fusion"]
    F --> RRF
    RRF --> TOP["Top 6 approved passages<br/>+ linked approved images"]
```

## Topic summary

After ingestion, and again after every review decision, the topic summary of the bot's knowledge is rebuilt (`scb_core.knowledge.topics`). It is **extractive**: the top-level headings of the approved chunks and their most frequent terms, at most 1,500 characters, with no model call. It is included in the answer call so the model can say what the bot *can* help with when a question falls outside it.

## Embeddings

Embeddings come from a local `sentence-transformers` model, `BAAI/bge-small-en-v1.5` (384 dimensions, MIT licence). There is no provider cost, it works offline, and it is English. The same model runs in `api-public` to embed queries and to run the grounding check. Changing the model triggers re-embedding.

!!! note "English only in 0.1.0"
    Multilingual knowledge bases and multilingual search are out of scope for 0.1.0. The bot replies in the visitor's language, but retrieval is English. Non-English answers always go to the judge model, because the local embedding model cannot compare them to the sources.

See the [Knowledge guide](../knowledge/index.md) for how to prepare documents.
