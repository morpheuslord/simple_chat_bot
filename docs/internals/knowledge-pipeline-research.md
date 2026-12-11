# Knowledge pipeline research (extraction, chunking, retrieval, graph)

Date: 2026-12. Scope: self-hosted, CPU-only, answers only from owner content. Read against `worker/.../processing/*`, `core/.../knowledge/{embedding,retrieval}.py`, `core/.../pipeline/reply.py`.

Confidence key: **[src]** = taken from a cited source; **[est]** = my estimate, benchmark on the target box before committing.

## 1. Recommended design (decisions)

Order follows the owner's priorities. Phases are independently shippable; do 1 to 3 first, they fix the observed failures.

### Phase 1: stop indexing junk (HTML + dedupe)  [biggest win, no new cost]

| Item | Decision |
|---|---|
| HTML main content | **trafilatura** (`favor_recall=True`, `include_tables=True`, `include_links=False`, `include_images=False`, `deduplicate=True`, output `html`), then hand the cleaned HTML to the existing Docling HTML path so headings/tables/lists keep structure. |
| Fallback | If trafilatura returns under 200 chars or under 15% of the visible text, use the full Docling conversion for that page and flag it `extraction=fallback`. |
| Cross-page repeated blocks | After a crawl finishes, hash every block (normalised: lowercase, collapse whitespace, strip digits) of every page. Drop any block seen on >= 3 pages **and** >= 30% of pages in that crawl. Run this before chunking. Also drop chunks whose text is >= 60% anchor text (link-density filter) as a safety net, including for non-crawl HTML. |
| Nav is not lost | Parse `<a>` from the **raw** HTML before cleaning and store them as a link graph (section 5). Menus become edges, not chunks. |
| Page metadata | Keep `<title>`, `meta description`, canonical URL, `og:*`, and JSON-LD (`Organization`, `Product`, `Service`, `FAQPage`, `BreadcrumbList`, `Article`). JSON-LD `FAQPage` becomes Q/A chunks directly. |

### Phase 2: contextual chunking (no LLM required, LLM optional)

| Item | Decision |
|---|---|
| Child chunk | Keep Docling `HybridChunker`, `merge_peers=True`, but `max_tokens=400` (not 512): the contextualised string (headings + context prefix) also counts against bge-small's 512 limit. Add ~15% overlap only for prose that is split mid-section; do not overlap across headings. Minimum 60 tokens: merge smaller siblings into the previous chunk (headings-only chunks are merged into the first child). |
| Context prefix (deterministic, always on, free) | `"{site/doc title} > {heading path} ({url path or page n})\n"` prepended to the **embedded** text and the tsvector text. Store separately as `chunk.context`. |
| Context prefix (LLM, optional per bot) | Anthropic-style Contextual Retrieval: 1 to 2 sentences (50 to 100 tokens) situating the chunk in its page/doc. Cost guard: only per page/section (not per whole 1 GB upload): input = the section parent (<= 3k tokens) + the chunk; hard per-source cap (default 300 chunks, 2M input tokens); use the cheap model tier; use provider prompt caching where offered. Skip chunks with < 80 tokens. |
| Parent | `section` = the heading subtree, split into parents of <= 1,800 tokens. Child rows point to `parent_id`. Parents are stored as text, **not embedded**. |
| What is embedded vs shown | Embed + tsvector: `context + text` (child). Send to the answer model: the **parent section** (or child +/- 1 neighbour if no section) wrapped as `[Source: title | heading path | url]` + text. Dedupe by parent so the same section is never sent twice. |
| Late chunking | **Skip.** Needs a long-context embedder (jina-v3 class, 8k); bge-small is 512. Independent comparison found it cheaper but less complete than contextual retrieval. |

### Phase 3: retrieval quality

| Item | Decision |
|---|---|
| Embedder | **Keep bge-small-en-v1.5 (384-d)** for now. Alternatives at 384-d (arctic-embed-s, MTEB retrieval 51.98 [src]) are within noise; the gain comes from context + reranking, not the model. Re-evaluate bge-base (768-d) only if the eval set (below) still misses after Phase 3. |
| Candidates | 30 vector + 30 full-text, RRF k=60 (unchanged). |
| Reranker | **FlashRank `ms-marco-MiniLM-L-12-v2`** (ONNX, ~34 MB, bake into the image) over the top 24 fused candidates. FlashRank's own repo benchmark: ~31 ms for 16 candidates on an Apple M-series CPU [src, single-author repo]; expect roughly 50 to 150 ms for 24 pairs on a 4-core homelab x86 [est]. Optional heavier `bge-reranker-base` (278M, multilingual): [est] 0.5 to 2 s for 24 pairs, only behind a toggle for non-English bots. `bge-reranker-v2-m3` (568M): not CPU-suitable for interactive chat. |
| Selection | Keep top **8** after rerank (was 6), drop any with rerank score below a floor (tune; start at the 10th percentile of positive eval scores), MMR-style dedupe: skip a candidate whose cosine to an already-chosen one is >= 0.92 or whose parent is already chosen. Cap 3 per page/source. |
| Expansion | Replace each chosen child with its parent; if the parent is > 1,800 tokens, use child +/- 1 neighbour. Total prompt budget for passages ~ 3,500 tokens. |
| pgvector dim switch cost | Changing dimension means: new column (`vector(768)`), re-embed every chunk (the worker must re-run the model; no re-crawl needed if text is stored), rebuild the index, flip `embed_model`. Roughly 3x CPU per chunk [est]. Not recommended before Phase 3 is measured. Use `halfvec` if 768+ is adopted. |

### Phase 4: page-wise PDF extraction

| Item | Decision |
|---|---|
| Per-page OCR decision | Before conversion, probe each page with `pypdfium2` (already a Docling dependency). OCR the page fully if any of: text chars < 40; > 25% of chars are `U+FFFD`/private-use/`(cid:`; alphabetic-word ratio < 0.5 (tokens that are not 2+ letters or digits); or an image covers > 50% of page area. Pages passing the checks keep the text layer. |
| Implementation | Docling cannot mix OCR modes in one pass. Run `convert(page_range=...)` twice: text pages with the current PDF options (`do_ocr` only for embedded bitmaps), and flagged pages with `RapidOcrOptions(mode=OcrMode.FULL_PAGE)` (already used for images), then merge in page order. Add `bitmap_area_threshold` explicitly (default differs across Docling versions [src]) at 0.05. |
| Page images | `generate_page_images=True`, `images_scale=1.5`. Save a JPEG (q80, ~1000 px wide) per page; store `page_image_id` on the chunk location so the dashboard/chat can show "page 7" and so the optional VLM step has input. Keep existing picture extraction. |
| OCR engine | Keep **RapidOCR + onnxruntime** (PP-OCR mobile models). Fastest CPU option inside Docling; Tesseract is slower and no better on clean scans. Parallelise by page across processes rather than raising threads. |
| VLM page captioning | Optional per bot, off by default. Only for pages with figures/charts/diagram-heavy layout or where OCR confidence is low. Send the page JPEG to the configured vision LLM, ask for a faithful description + data readout, store as a chunk typed `page_caption` linked to the page. Cap: `max_vlm_pages` per source (default 50) and a monthly token budget; show estimated cost before running. Do not use Docling's local SmolDocling/Granite-Docling VLM on CPU for the default path (too slow [est]). |

### Phase 5: lightweight ontology / relational chunking

Full detail in section 7. Summary: hierarchy tree (headings) + hyperlink graph (crawl) + JSON-LD facts + entity mentions via CPU NER. No GraphRAG/LightRAG/HippoRAG, no graph database, no community summaries.

### Evaluation gate (do first)

Build 30 to 50 real owner questions with the expected page/section, store in `tests/eval/`, and report hit@8 and answer groundedness before and after each phase. Without this, every number above is unvalidated for this corpus.

---

## 2. Findings that matter for this repo

- `converter._build_converter` registers `HTMLFormatOption()` with defaults: Docling's HTML backend converts the **whole DOM** (nav, footer, menus). That directly produces the `- [Managed security (MSSP)](../mssp.html)` chunks. Docling has no boilerplate removal; it must happen before it.
- PDF options set `do_ocr=True` with default `OcrMode.DEFAULT`: OCR only triggers on bitmap regions above the area threshold, so scanned or broken-text-layer pages can pass through poorly. `generate_page_images` is not set (only picture images).
- `chunker.chunk` embeds `chunker.contextualize(raw)` (headings + text), good, but there is no parent link and `reply.py` sends the same small child text.
- `retrieval.py` is sound (hybrid + RRF). Missing: reranker, dedupe, expansion.

## 3. HTML extraction: why trafilatura

- Independent evaluation (Bevendorff et al., SIGIR 2023) found Readability, Trafilatura and DOM Distiller the most robust heuristic extractors; the SIGIR 2025 multilingual follow-up again uses Trafilatura and Readability as the heuristic baselines [src]. Trafilatura's own benchmark puts it ahead of readability-lxml on F1 (self-reported, treat with caution) [src].
- Trafilatura also handles tables, lists, headings, metadata, and has built-in duplicate detection; pure-Python, no model download, tens of ms per page [est].
- Readability favours article pages and can drop landing pages (product grids, feature lists) which are common on company sites; `favor_recall` mitigates this in trafilatura.
- Cross-page dedupe is still required: footers/CTAs that survive single-page extraction repeat on every page.

## 4. Chunking and context

- Contextual Retrieval: top-20 failure rate 5.7% baseline, 3.7% with contextual embeddings, 2.9% with contextual BM25 as well, 1.9% with reranking (67% fewer failures); one-time cost about $1.02 per million document tokens with prompt caching (800-token chunks, ~100 generated tokens each); they pass top-20 chunks and rerank from top-150 [src]. For a 200-page crawl (~150k tokens) that is roughly $0.15 at Claude-class pricing and less with a small model [est from src].
- Our deterministic prefix (title + heading path + URL) captures most of the "which page/section is this" signal for free, and also feeds the tsvector (the BM25 half).
- Chunk size is dataset dependent: 64 to 128 tokens best for fact-style answers, 512 to 1024 for broader questions; effects are non-linear and model dependent [src]. Hence small children (precise match) with large parents (context for the answer), the standard small-to-big pattern.
- Late chunking (embed whole doc, then pool per chunk) is cheaper than LLM context but an independent RAG comparison found lower relevance/completeness than contextual retrieval [src], and needs a long-context embedder.

## 5. Reranker and embedder notes

- Reranking is the single cheapest large gain after context (Anthropic: 49% to 67% failure reduction when added) [src].
- Latency evidence is thin. Only hard CPU datapoint: FlashRank MiniLM-L12 about 31 ms / 16 docs on an M-series CPU [src]. bge-reranker-v2-m3 reported at ~241 ms average and bge-base-sized reranker ~109 ms for 200 candidates in papers that do not state hardware (likely GPU) [src, unreliable for CPU]. Benchmark on the real box.
- Embedders: arctic-embed-s 33M params, 384-d, MTEB retrieval 51.98 [src]; nomic-embed-text-v1.5 is 768-d native, 50.8 at 256-d truncation [src]. No robust evidence that swapping beats adding context + reranking at this size.

## 6. PDF pipeline notes

- Docling options: `generate_page_images` (default False) renders per-page PNGs; `bitmap_area_threshold` controls when bitmap regions get OCR (default has differed across versions: 0.05 vs 0.2) [src]; `force_backend_text` is for the VLM pipeline only [src].
- Text-layer heuristics above are standard practice (empty text, garbled glyph ratio, image coverage) [est: thresholds to be tuned on owner PDFs].

## 7. Ontology / graph design (lightest that helps)

Evidence: GraphRAG is the most expensive to index (community summaries); LightRAG is about one LLM call per chunk at index time and heavier at query time; HippoRAG about 2n calls in theory; reports disagree on real cost [src]. Microsoft's LazyGraphRAG claims indexing equal to vector RAG (0.1% of GraphRAG) by using NLP at index time and deferring LLM work to query time [src]. For a small business site/doc set (hundreds of pages), the questions are mostly local ("what does service X include", "how do I contact"), so a full entity graph with summaries is not justified. The free structure already in the data is.

**Free ontology, in priority order**
1. **Heading hierarchy**: page > section > subsection > chunk (`parent_id`, `ordinal`, `prev/next`).
2. **Hyperlink graph** from crawls: edge `src_page -> dst_page` with anchor text, whether it was in main content or in nav/footer. Nav anchor text doubles as the page's "alias/label" (`Managed security (MSSP)` is the name of `/mssp.html`) and is great for query to page matching.
3. **JSON-LD/schema.org**: `Organization`, `Service`, `Product`, `FAQPage`, `ContactPoint`, `BreadcrumbList` give typed entities and relations with no model.
4. **Entities via CPU NER**: spaCy `en_core_web_sm` (ORG/PRODUCT/GPE/PERSON, ~10 ms/chunk [est]) or **GLiNER** (zero-shot labels such as `service`, `product`, `feature`, `location`, `person`, `standard`; encoder, CPU-feasible, GLiNER2 reports ~2.6x faster than GPT-4o on CPU [src]; LLM-free). Relations: co-occurrence in the same chunk/section (`mentions`), plus JSON-LD and link edges. Optional LLM relation extraction (subject, predicate, object) only for the top N chunks per source (cost-capped), since GLiNER tags spans but does not normalise or reason [src].

**Tables to add (Postgres, per bot, no graph DB)**

```
kb_chunk            + parent_id uuid null, section_path text[], prev_id, next_id,
                      context text, kind text   -- 'child' | 'page_caption' | 'faq' | 'jsonld'
kb_section          id, bot_id, source_id, page_id, heading_path text[], text, token_count
kb_page             id, bot_id, source_id, url, canonical_url, title, description, content_hash,
                      extraction text            -- 'trafilatura' | 'fallback'
kb_page_link        bot_id, src_page_id, dst_page_id, anchor_text, in_main bool, UNIQUE(src,dst,anchor)
kb_entity           id, bot_id, norm_name, display_name, type, aliases text[],
                      UNIQUE(bot_id, norm_name, type)   -- + pg_trgm GIN on norm_name
kb_entity_mention   chunk_id, entity_id, count, PRIMARY KEY(chunk_id, entity_id)
kb_relation         bot_id, src_entity, predicate, dst_entity, chunk_id, source text, confidence
                      -- source: 'jsonld' | 'link' | 'cooccur' | 'llm'
```

Entity normalisation: lowercase, strip legal suffixes/punctuation, merge on exact norm_name or trigram similarity >= 0.9 within a bot. Cap entities per chunk (10) and drop entities mentioned in > 30% of chunks (site brand name = noise).

**How retrieval uses it (after rerank, before prompt assembly)**
1. Entities in the query: match `norm_name` by exact or `pg_trgm` > 0.6 (and anchor texts of `kb_page_link`).
2. Candidate adds (max 4 extra chunks, each deduped by parent): (a) chunks mentioning the same entity ranked by the base score; (b) main chunk of pages linked from the top-3 pages whose anchor text matches the query; (c) the `FAQ`/`jsonld` chunk of the matched entity.
3. Re-score the added chunks with the reranker and keep only those above the floor; assemble within the 3,500-token budget.
4. Optionally include a one-line "related pages" list (title + url) as plain text in the prompt so the model can point users to them.

**Not recommended now**: GraphRAG/community summaries, LightRAG's dual-level graph store, HippoRAG's PPR, any graph DB. Revisit only if eval shows multi-hop failures that expansion cannot fix.

## 8. Cost and ops bounds

- Deterministic path (trafilatura, dedupe, prefix, NER, FlashRank): zero LLM cost; adds roughly seconds per page at ingest [est] and ~100 ms per query.
- LLM options are per-bot toggles with: input-token cap per source, per-month budget, estimate shown before running, resumable job state, and a content-hash cache so re-crawls do not re-pay for unchanged chunks.
- Models (FlashRank ONNX, GLiNER/spaCy) must be baked into images; `HF_HUB_OFFLINE=1` stays.
- Re-embedding is required when prefix logic changes: store `chunk.context` and `pipeline_version` so a re-index is a background job without re-fetching.

## 9. Sources

- Anthropic, Introducing Contextual Retrieval: https://www.anthropic.com/engineering/contextual-retrieval
- Anthropic cookbook, contextual embeddings guide: https://platform.claude.com/cookbook/capabilities-contextual-embeddings-guide
- Trafilatura evaluation: https://trafilatura.readthedocs.io/en/latest/evaluation.html
- Bevendorff et al., An empirical comparison of web content extraction algorithms (SIGIR 2023) slides: https://webis.de/downloads/publications/slides/bevendorff_2023b.pdf
- SIGIR 2025 multilingual extraction paper: https://dias.users.greyc.fr/publications/sigir2025.pdf
- Docling pipeline options: https://docling-project.github.io/docling/reference/pipeline_options
- Late Chunking paper: https://arxiv.org/html/2409.04701v3
- Jina, late chunking vs contextual retrieval: https://jina.ai/news/what-late-chunking-really-is-and-what-its-not-part-ii/
- Reconstructing Context: chunking strategies for RAG: https://arxiv.org/pdf/2504.19754
- Rethinking chunk size for long-document retrieval: https://arxiv.org/html/2505.21700v2
- Arctic-Embed: https://arxiv.org/html/2405.05374v1
- Snowflake Arctic Embed M v1.5: https://www.snowflake.com/en/engineering-blog/arctic-embed-m-v1-5-enterprise-retrieval
- FlashRank-based reranking benchmarks: https://awesome.ecosyste.ms/projects/github.com%2Fclouatre-labs%2Frag-reranking-benchmarks
- MemReranker (reranker latencies, hardware unstated): https://arxiv.org/pdf/2605.06132
- Microsoft LazyGraphRAG: https://www.microsoft.com/en-us/research/blog/lazygraphrag/
- RAG vs GraphRAG systematic evaluation: https://arxiv.org/pdf/2502.11371
- When to use graphs in RAG: https://arxiv.org/pdf/2506.05690
- GraphRAG-Bench: https://arxiv.org/pdf/2506.02404
- E2GraphRAG efficiency: https://arxiv.org/pdf/2505.24226
- LinearRAG (LightRAG index/retrieval timings): https://arxiv.org/pdf/2510.10114
- HippoRAG 2 (From RAG to Memory): https://arxiv.org/pdf/2502.14802
- GLiNER-Relex: https://arxiv.org/pdf/2605.10108
- GLiNER2: https://arxiv.org/pdf/2507.18546
