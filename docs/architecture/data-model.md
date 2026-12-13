# Data model

The schema is built by the Alembic migrations in `core/src/scb_core/db/migrations/versions/` (`0001` creates every table, `0002` adds the `source_file` media kind, `0006` adds the knowledge-graph tables). Primary keys are UUIDs (`uuid4`) unless noted (`requests` and `stage_usage` use a `bigint` counter, `settings` its text key, `signing_keys` the `kid`). Every table has `created_at` and `updated_at` (timestamptz).

## Entity relationships

### Administration and providers

```mermaid
erDiagram
    admins ||--o{ admin_sessions : has
    admins ||--o{ test_runs : starts
    admins ||--o{ bans : creates
    admins ||--o{ ip_exemptions : creates
    providers {
        uuid id PK
        text name
        text kind
        text base_url
        bytea credentials
        bool enabled
    }
    model_prices {
        uuid id PK
        text provider_kind
        text model_name
        numeric input_per_mtok
        numeric output_per_mtok
        numeric cache_read_per_mtok
        numeric cache_write_per_mtok
        text source
    }
    admins {
        uuid id PK
        text email UK
        text password_hash
        bytea totp_secret
        bool is_active
        text role
        jsonb permissions
    }
    admin_sessions {
        uuid id PK
        uuid admin_id FK
        text token_hash UK
        timestamptz expires_at
        inet ip
        text user_agent
    }
```

### Bots and knowledge

```mermaid
erDiagram
    bots ||--o{ media : owns
    bots ||--o{ knowledge_sources : has
    bots ||--o{ knowledge_chunks : has
    bots ||--o{ knowledge_images : has
    bots ||--o| bot_topic_summaries : summarised_by
    knowledge_sources ||--o{ knowledge_chunks : produces
    knowledge_sources ||--o{ knowledge_images : produces
    media ||--o{ knowledge_images : stores
    knowledge_chunks ||--o{ chunk_images : links
    knowledge_images ||--o{ chunk_images : links
    bots {
        uuid id PK
        text public_id UK
        text name
        bool enabled
        text_array allowed_origins
        jsonb config
    }
    media {
        uuid id PK
        uuid bot_id FK
        text kind
        text path
        text mime
        int bytes
        text sha256
    }
    knowledge_sources {
        uuid id PK
        uuid bot_id FK
        text kind
        text origin
        text filename
        jsonb settings
        text status
        text error
        timestamptz last_ingested_at
    }
    knowledge_chunks {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        int ordinal
        text text
        text_array headings
        jsonb location
        text state
        text_array screen_reasons
        tsvector tsv
        vector embedding
    }
    knowledge_images {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        uuid media_id FK
        text caption
        text ocr_text
        jsonb location
        text state
        text_array screen_reasons
    }
    chunk_images {
        uuid chunk_id PK
        uuid image_id PK
    }
    bot_topic_summaries {
        uuid id PK
        uuid bot_id UK
        text summary
    }
```

### Knowledge graph

Added by migration `0006`; see [Knowledge graph](../knowledge/ontology.md). Every row carries `bot_id` and `source_id` and is deleted with its source (and, for mentions and relations, with its chunk).

```mermaid
erDiagram
    knowledge_sources ||--o{ knowledge_pages : fetched
    knowledge_pages ||--o{ knowledge_page_links : links_from
    knowledge_sources ||--o{ knowledge_entities : names
    knowledge_pages ||--o| knowledge_entities : titled
    knowledge_entities ||--o{ knowledge_entity_mentions : mentioned_in
    knowledge_chunks ||--o{ knowledge_entity_mentions : mentions
    knowledge_entities ||--o{ knowledge_relations : subject_or_object
    knowledge_chunks |o--o{ knowledge_relations : evidence
    knowledge_pages {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        text url
        text url_key
        text canonical
        text title
        text description
    }
    knowledge_page_links {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        uuid page_id FK
        text target_key
        text anchor_text
    }
    knowledge_entities {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        uuid page_id FK
        text name
        text norm_name
        text type
        text_array aliases
    }
    knowledge_entity_mentions {
        uuid entity_id PK
        uuid chunk_id PK
        uuid bot_id FK
        int count
    }
    knowledge_relations {
        uuid id PK
        uuid bot_id FK
        uuid source_id FK
        uuid subject_id FK
        text predicate
        uuid object_id FK
        uuid chunk_id FK
        text method
        float weight
    }
```

### Traffic, usage and testing

```mermaid
erDiagram
    bots ||--o{ requests : receives
    requests ||--o{ stage_usage : costs
    bots ||--o{ stage_usage : spends
    bots ||--o{ test_sets : has
    test_sets ||--o{ test_cases : contains
    test_sets ||--o{ test_runs : runs
    test_runs ||--o{ test_run_results : yields
    test_cases ||--o{ test_run_results : produces
    test_run_results ||--o{ stage_usage : costs
    requests {
        bigint id PK
        timestamptz at
        uuid bot_id FK
        text session_id
        inet ip
        text ip_hash
        text country
        text kind
        text label
        text event
        text message
        text reply
        text outcome
        int score_delta
        jsonb details
    }
    stage_usage {
        bigint id PK
        bigint request_id FK
        uuid test_run_result_id FK
        uuid bot_id FK
        text stage
        text provider_kind
        text model_name
        int input_tokens
        int output_tokens
        int cache_read_tokens
        int cache_write_tokens
        int model_requests
        int tool_calls
        numeric cost_usd
        int latency_ms
        bool is_test
    }
    test_sets {
        uuid id PK
        uuid bot_id FK
        text name
    }
    test_cases {
        uuid id PK
        uuid test_set_id FK
        text question
        jsonb history
        text expected_label
        text_array must_mention
        text_array must_not_mention
    }
    test_runs {
        uuid id PK
        uuid test_set_id FK
        uuid bot_id FK
        jsonb overrides
        uuid started_by FK
        text status
        jsonb totals
    }
    test_run_results {
        uuid id PK
        uuid test_run_id FK
        uuid test_case_id FK
        text question
        text reply
        text label
        bool passed
        jsonb trace
    }
```

### Abuse control and settings

```mermaid
erDiagram
    bots ||--o{ bans : scoped_to
    admins ||--o{ bans : created_by
    bans {
        uuid id PK
        cidr network
        text ip_hash
        text scope
        uuid bot_id FK
        text kind
        text reason
        timestamptz starts_at
        timestamptz ends_at
        uuid created_by FK
        bool flagged_for_permanent
        bigint_array evidence_request_ids
        timestamptz lifted_at
        jsonb signals
        bool false_positive
        text lift_note
    }
    ip_exemptions {
        uuid id PK
        cidr network UK
        text note
        uuid created_by FK
    }
    settings {
        text key PK
        jsonb value
    }
    signing_keys {
        text kid PK
        bytea secret
        timestamptz created_at
        timestamptz retired_at
    }
```

## Table reference

| Table | Purpose | Notes |
|---|---|---|
| `admins` | Dashboard users | `email` unique. `password_hash` is argon2. `totp_secret` is sealed. `role` is `owner`, `editor`, `viewer` or `custom` (default `viewer`; migration 0003 made every existing admin an `owner`). `permissions` is `{area: level}` and only read for `custom`; the API computes effective access from the role in one place. |
| `admin_sessions` | Signed-in dashboard sessions | `token_hash` unique. Only the hash of the token is stored. |
| `providers` | Configured LLM providers | `kind` is one of `openai`, `anthropic`, `google`, `groq`, `mistral`, `openrouter`, `bedrock`, `ollama`, `openai_compatible`. `credentials` is sealed (AES-256-GCM). |
| `model_prices` | Price per million tokens | `numeric(12,6)`. Unique on `(provider_kind, model_name)`. `source` is `default` or `manual`. |
| `bots` | Bot identity and configuration | `public_id` unique. `allowed_origins` is `text[]`. `config` is `jsonb` (look, limits, sales, models, messages, scoring). |
| `media` | Stored files | `kind` is `logo`, `bubble_icon`, `knowledge_image` or `source_file` (an uploaded knowledge file before conversion, added by migration `0002`). File lives in the media folder (`MEDIA_DIR`, host `SCB_DATA_DIR/media`) at `path`. |
| `knowledge_sources` | Files, URLs and crawls | `status`: `queued`, `converting`, `ocr`, `screening`, `embedding`, `ready`, `needs_review`, `failed`. For a file, `settings.media_id` names its `source_file` media row. For a URL or crawl, `settings` holds `max_depth`, `max_pages`, `use_sitemap` and `recrawl_every_hours`. |
| `knowledge_chunks` | Searchable passages | `state`: `approved`, `held`, `excluded`. `tsv` is generated from `context` and `text` (migration `0005`). `embedding` is `vector(384)`. HNSW index (cosine) on `embedding`, GIN on `tsv`. `section_text` (migration `0005`) is no longer written or read: sections are built at question time from approved chunks only, so held or excluded text cannot ride along with a sibling. |
| `knowledge_images` | Figures and uploaded images | Linked to a `media` file, with caption, OCR text and a state. |
| `chunk_images` | Which images belong to which chunks | Composite primary key `(chunk_id, image_id)`. |
| `knowledge_pages` | Fetched pages of URL and crawl sources | `url` as fetched (chunks carry it in `location.url`), `url_key` normalised (lower-case host, no fragment or trailing slash). Unique on `(source_id, url)`. |
| `knowledge_page_links` | Same-site links between pages, with anchor text | `target_key` is normalised like `url_key` and may point at a page of another source of the bot. |
| `knowledge_entities` | Named things per source | `type` is `page`, `document`, `section`, `term` or a schema.org kind (`organization`, `product`, `service` ...). `norm_name` and `aliases` are normalised for matching. Unique on `(source_id, norm_name, type)`. GIN trigram index (`pg_trgm`, created by `0006`) on `norm_name`, GIN on `aliases`. |
| `knowledge_entity_mentions` | Which chunk names which entity | Composite primary key `(entity_id, chunk_id)`, `count` of mentions. |
| `knowledge_relations` | `subject predicate object` facts | `method` is `json_ld`, `heading`, `link`, `cooccurrence` or `llm`. `chunk_id` is the chunk the fact was read from, when there is one. `weight` is 1 for stated facts and the number of shared chunks for co-occurrence. Retrieval only follows these rows to `approved` chunks. |
| `bot_topic_summaries` | Short topic summary per bot | One row per bot. Extractive (headings and frequent terms, no model call), rebuilt after ingestion and after review decisions. |
| `requests` | One row per chat message and per security event | `kind` is `chat` or `security`. Deleted after `RETENTION_DAYS`. |
| `stage_usage` | One row per pipeline stage | `stage` is `answer`, `judge` or `embed_query`. `provider_kind` is a provider kind, `none` (the stage ended without a model) or `local` (the on-box embedding model). `is_test` separates playground and test-run spend. |
| `test_sets`, `test_cases` | Saved evaluation questions | `expected_label`, `must_mention`, `must_not_mention`. |
| `test_runs`, `test_run_results` | Evaluation runs and per-case results | `overrides` records which model setup was used. |
| `bans` | Active and past bans | `scope` is `install` or `bot`. `kind` is `temporary`, `manual` or `permanent`. `evidence_request_ids` links to `requests`. `signals` (migration 0008) is the list of scored events that led to an automatic ban (`event`, `strength`, `points`, `at`). `false_positive` marks a ban lifted as a mistake, which escalation and the permanent flag ignore; `lift_note` is the admin's note (500 characters at most). |
| `ip_exemptions` | Never scored, never banned | `network` unique. |
| `settings` | Install-wide key/value | Keys `gateway_policy` (stored in seconds, with the gateway's own field names), `answer_mode`, `test_spend_cap_usd` and `defaults`. |
| `signing_keys` | Keys for session, embed and media tokens | `secret` is sealed. Rotated lazily every 24 hours under a Postgres advisory lock, by whichever API process first needs a key. A retired key still verifies for 25 hours. |

## Secrets in the database

Anything secret in Postgres is sealed with AES-256-GCM by `SecretBox`, using a sub-key derived from `APP_MASTER_KEY` with HKDF-SHA256 and a per-purpose label. That covers provider credentials, TOTP secrets and signing key secrets. A database backup is useless without the master key. See [Key rotation](../operations/key-rotation.md).

## Retention

Only `requests` (and the `stage_usage` rows hanging off them) are subject to `RETENTION_DAYS`. See [Retention](../operations/retention.md).
