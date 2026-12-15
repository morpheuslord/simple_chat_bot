# Components

## Containers

| Service | Image | Role | Publishes a port |
|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg17` | Bots, knowledge, vectors, logs, bans, settings | no |
| `redis` | `redis:8-alpine` | Sessions, challenges, counters, scores, ban mirror, job queue, worker heartbeat | no |
| `api-public` | `simple-chat-bot-api` | Internet-facing API: loader, embed page, session, chat, media | yes, `PUBLIC_API_PORT` for local testing; visitors use the chat tunnel |
| `api-admin` | `simple-chat-bot-api` | Admin API for the dashboard. Runs the database migrations on start (`serve admin --migrate`) and hands the media folder to the app user | no |
| `worker` | `simple-chat-bot-worker` | Ingestion, crawls, scheduled re-crawls and retention cleanup | no |
| `dashboard` | `simple-chat-bot-dashboard` | nginx serving the React SPA, proxying `/api/`. Port 8080 is the local listener, port 8088 the console listener | yes, `DASHBOARD_BIND:DASHBOARD_PORT` (8080 only) |
| `cloudflared` | `cloudflare/cloudflared` | Chat tunnel connector, token from `TUNNEL_TOKEN` | no |
| `console-tunnel` | `simple-chat-bot-api` | Runs the remote console's tunnel connector with `CONSOLE_TUNNEL_TOKEN` or the token saved in the dashboard; idle while remote access is off | no |

Every service is long-running, so nothing sits in an `exited` state and a compose manager reports the stack healthy. `api-public`, `worker`, `dashboard` and `console-tunnel` wait for `api-admin` to be healthy, which means the schema is already current when they start.

## Persistent data

All state lives in host folders under `SCB_DATA_DIR` (set in `.env`, for example `./data`), bind-mounted into the containers:

| Host folder | Container path | Mounted in |
|---|---|---|
| `postgres/` | `/var/lib/postgresql/data` | `postgres` |
| `redis/` | `/data` | `redis` |
| `media/` | `/data/media` | `api-public`, `api-admin`, `worker` |

## Component view of the public API

```mermaid
flowchart TB
    subgraph PublicApp["api-public (FastAPI)"]
        direction TB
        RT["Routes<br/>loader, embed, session, chat, media"]
        SEC["Security<br/>IP trust, origin policy, tickets"]
        GW["Gateway<br/>AbuseGuard, BanService, rate limits"]
        PIPE["AnswerPipeline<br/>guard, retrieve, answer, check, judge"]
        LOGR["RequestLog"]
    end
    subgraph Core["scb_core (shared library)"]
        SET["Settings and Clock"]
        CRY["Crypto<br/>KeyDerivation, SecretBox, SignedTokenCodec, SigningKeyRing"]
        BOTS["Bots<br/>BotRepository, OriginPolicy"]
        KNOW["Knowledge<br/>embedding, retrieval, images"]
        LLMF["LLM<br/>ModelFactory, PriceBook, usage"]
        SCR["Screening<br/>SensitivityScanner"]
        DBL["Database, RedisStore"]
    end
    RT --> SEC --> GW --> PIPE
    PIPE --> KNOW
    PIPE --> LLMF
    PIPE --> SCR
    GW --> DBL
    SEC --> CRY
    RT --> BOTS
    PIPE --> LOGR --> DBL
```

## Component view of the worker

```mermaid
flowchart TB
    subgraph Worker["worker"]
        JC["Job consumer"]
        SCH["Scheduler"]
        ING["Ingestion<br/>convert, OCR, chunk"]
        CRL["Crawler<br/>robots, depth, private-address block"]
        SCRN["Screening"]
        EMB["Embedding"]
        SUM["Topic summary"]
        RET["Retention cleanup"]
        HB["Heartbeat"]
    end
    Q[("Redis job queue")] --> JC --> ING
    JC --> CRL --> ING
    ING --> SCRN --> EMB --> SUM
    SCH --> RET
    SCH --> CRL
    HB --> Q
    EMB --> PG[("Postgres")]
    RET --> PG
```

## Shared library: `scb_core`

Both APIs and the worker use one Python package, so models and database code are not duplicated.

| Area | Responsibility |
|---|---|
| `settings`, `clock` | `AppSettings` from the environment, injectable `Clock` for tests |
| `db` | `Database`, ORM models, Alembic migrations |
| `redis_store` | `RedisStore` with the `scb:` key prefix |
| `crypto` | HKDF key derivation, AES-256-GCM `SecretBox`, signed tokens, signing key ring |
| `bots` | `BotRepository`, `BotConfig` models, `OriginPolicy` |
| `abuse` | `AbuseGuard`, `BanService`, `ExemptionList`, scoring events |
| `knowledge` | Embedder, retrieval, images, topic summary store (`knowledge.topics`), ingestion queue (`knowledge.jobs`), source models |
| `screening` | `SensitivityScanner` |
| `llm` | `ModelFactory`, credential sealing, price book, usage recording |
| `pipeline` | `AnswerPipeline` and its stages, spend ledger, `CostCalculator`, `AnswerPipelineAssembly` |
| `request_log` | Writing `requests` rows |

## What talks to what

```mermaid
flowchart LR
    PUB["api-public"] -->|read/write| PG[("Postgres")]
    PUB -->|read/write| RD[("Redis")]
    PUB -->|read| MED[("media")]
    PUB -->|chat calls| LLM["Providers"]
    ADM["api-admin"] -->|read/write| PG
    ADM -->|read/write| RD
    ADM -->|write uploads| MED
    ADM -->|playground, test runs, provider test| LLM
    WRK["worker"] -->|read/write| PG
    WRK -->|jobs| RD
    WRK -->|write images| MED
    WRK -->|crawl| WEB["Public web"]
    DSH["dashboard"] -->|proxy| ADM
    CFD["cloudflared"] --> PUB
```
