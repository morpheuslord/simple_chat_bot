# Knowledge graph (light ontology)

Every source also gets a small graph of what it talks about: its pages, the links between them, the named things in it and how they relate. It is built at ingest from structure that is already in the content, with no model and no download, and it is used at question time to find a few passages that search alone would miss.

It is deliberately light: no graph database, no community summaries, no GraphRAG or LightRAG framework. Everything is five Postgres tables per bot (see [Data model](../architecture/data-model.md)).

## What is extracted

| From | Becomes |
|---|---|
| Each fetched page | a `page` entity named by its title (the part before ` \| ` or ` - `), with the full title and the URL slug as aliases. Every chunk of the page mentions it. |
| Links between pages of the same site | a stored link with its anchor text, a `links_to` relation, and the anchor text as an alias of the page it points to ("Managed security (MSSP)" names `/mssp.html`). Generic anchors such as "Read more" are not aliases. Links to other sites are dropped. |
| Headings | a `section` entity per heading, `part_of` the heading above it, or of its page or document. The heading tree is a free taxonomy: `Managed security > Detection`. A heading that sits under several different parents ("Overview", "Pricing") names nothing on its own and is skipped. |
| A file's title | a `document` entity that every chunk mentions. |
| schema.org JSON-LD | typed entities (organization, product, service, offer, brand, person, place, contact, question, article, event ...) with their alternate names as aliases, and relations from their properties (`has_offer`, `has_brand`, `provided_by`, `part_of`, `located_at`, `has_contact`, `about` ...). `BreadcrumbList` chains pages with `part_of`; `FAQPage` questions become `question` entities. |
| Repeated terms | capitalised phrases of two or more words ("Security Operations Centre") and acronyms ("SIEM") that appear in at least two chunks or in a heading, as `term` entities. "Managed Security Service Provider (MSSP)" makes MSSP an alias. |
| Mentions | every chunk that names an entity or one of its aliases, as whole words. One-word names are only looked for when written in capitals or as an alias, and a name found in more than 30% of a source's chunks (the brand, usually) keeps no text mentions. |
| Co-occurrence | a weak `co_occurs_with` relation between names that share a chunk, weighted by how many chunks they share. |

Names are normalised the same way when stored and when matched: case and accents folded, punctuation dropped, a trailing legal form (`Inc`, `Ltd`, `GmbH` ...) removed.

Caps per source keep a large crawl cheap: 500 entities, 2,000 relations, 2,000 links, 12 aliases per entity, 50 mentions per entity, 10 text mentions per chunk. If extraction fails, the source is still stored, without a graph, and gets a warning.

### Optional model relations

`LlmRelations` can ask a model for `(subject, predicate, object)` facts from the chunks that name the most entities, capped per source (50 chunks, 200,000 input characters). It is off by default (`WORKER_LLM_RELATIONS`), and no model is wired to the worker yet, so nothing is sent anywhere.

## How answers use it

```mermaid
flowchart TD
    Q["Question"] --> S["Hybrid search, filters, MMR: k passages"]
    S --> E["Entities named in the question<br/>(exact name or alias, or trigram >= 0.6 for 2+ words)"]
    S --> L["Pages linked from the top 3 hits<br/>with anchor words from the question"]
    E --> C["Approved chunks that mention them,<br/>or carry a stated relation about them"]
    L --> P["Approved chunks of those pages"]
    C --> B["Context step: sections, neighbours, up to 4 extras,<br/>10,000 characters added at most"]
    P --> B
    S --> B
    B --> A["Answer model"]
```

1. Search runs as before (vector and full-text, fused, link-list chunks dropped, MMR).
2. **Parent expansion.** A hit's heading section is built when the question is asked: every `approved` chunk of the same bot, source and page whose heading path is exactly the hit's, in reading order, with the chunk overlap cut. One extra query fetches the sections for all hits. A hit with no headings has no section (it would be the whole document), and a section over 4,000 characters is not used. When a section is used it replaces the neighbour chunks. A section is sent once, even when two hits sit in it. Nothing stored at ingestion is used for this (the old `section_text` column is no longer written or read), so a chunk that is held, or excluded later by an admin, drops out of its siblings' sections straight away.
3. **Graph expansion.** Up to 4 extra passages: chunks that mention an entity the question names, or that sit on a page a top hit links to with the question's words. They pass the same menu filter and duplicate checks, and are dropped if their text is already shown inside a section. An extra is sent as its own chunk text only, never with a section or neighbours.
4. **Budget.** The hits themselves are always sent. Everything added around them (sections, neighbours, extras) shares one budget of 10,000 characters. The three best hits go first, each taking at most a fair share of what is left, so one large section cannot use it all; then the graph extras; then the remaining hits, each up to an even share of what is still left.

Only `approved` chunks of the same bot are ever added, so held or excluded content never reaches an answer through the graph. Each passage carries `via`: `search`, `section` (a search hit widened to its section), `entity` or `link`, plus the names or anchor text that brought it in. The dashboard's retrieval preview and the playground trace show it.

## Re-ingest to build it

The tables arrive empty with migration `0006`. Sources ingested before it have no graph, and graph expansion simply finds nothing for them. Re-ingest a source (or wait for its scheduled re-crawl) to build its graph. Re-ingesting replaces the source's graph; deleting the source deletes it.
