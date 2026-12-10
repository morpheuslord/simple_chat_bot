# Repository layout

```text
pyproject.toml            workspace root (tool config: ruff, mypy, pytest)
core/src/scb_core/        shared library: settings, db, crypto, abuse, knowledge, llm, pipeline
api/src/scb_api/          FastAPI apps: public/, admin/, cli.py, static/, templates/
worker/src/scb_worker/    ingestion + scheduled jobs
widget/                   TypeScript (Vite): loader.js + embed widget
dashboard/                React + TypeScript (Vite) + nginx image
deploy/                   compose.yaml, compose.dev.yaml, .env.example, cloudflared/
.github/workflows/        ci.yml, release.yml, docs.yml
docs/                     this site, plus design spec and plans under superpowers/
mkdocs.yml                the site configuration
```

```mermaid
flowchart TD
    ROOT["repo root"] --> CORE["core/<br/>scb_core"]
    ROOT --> API["api/<br/>scb_api"]
    ROOT --> WRK["worker/<br/>scb_worker"]
    ROOT --> WID["widget/"]
    ROOT --> DSH["dashboard/"]
    ROOT --> DEP["deploy/"]
    ROOT --> GH[".github/workflows/"]
    ROOT --> DOC["docs/ and mkdocs.yml"]
    API -->|"depends on"| CORE
    WRK -->|"depends on"| CORE
    WID -->|"built into"| API
    DSH -->|"talks to"| API
```

## `scb_core` packages

| Package | Responsibility |
|---|---|
| `settings`, `clock`, `redis_store` | Configuration, injectable time, Redis wrapper |
| `db/` | `Database`, ORM models in `db.models`, Alembic migrations (all tables) |
| `crypto/` | `KeyDerivation`, `SecretBox`, `SignedTokenCodec`, `SigningKeyRing` |
| `bots/` | `BotConfig`, `BotView`, `BotRepository`, `OriginPolicy` |
| `abuse/` | `ScoringEvent`, `AbuseGuard`, `BanService`, `ExemptionList` |
| `request_log.py` | Writing `requests` rows |
| `knowledge/` | `KnowledgeEmbedder`, models, retrieval, images, `topics` (topic summary), `jobs` (`IngestionQueue`) |
| `screening/` | `SensitivityScanner` |
| `llm/` | `ModelFactory`, credential sealer and provider store, `PriceBook`, usage records |
| `pipeline/` | `AnswerPipeline`, `AnswerPipelineAssembly`, `ChatTurn`, `ChatReply`, spend ledger, `CostCalculator` |
| `testing.py` | Shared pytest fixtures |

## `scb_api`

| Package | Responsibility |
|---|---|
| `public/` | The internet-facing routes |
| `admin/` | The dashboard's routes |
| `security/` | Challenges, sessions, signed token claims, Turnstile, headers and CSP, middleware |
| `templates/` | Embed and unavailable pages |
| `static/` | `loader.js` and `widget/widget.js`, `widget.css` plus the lazily loaded `chunk-*.js` diagram chunks (built from `widget/`) |
| `cli.py` | `scb-api serve [--migrate]`, `migrate`, `healthcheck`, `bots create`; `PrivilegeDrop` (root start-up: chown media, then become `app`) |

The worker's CLI is `worker/src/scb_worker/cli.py` (`scb-worker run`, `healthcheck`, `download-models`).

## Workstream map

The first build was split into parallel workstreams. This table shows which area each one produced, which is useful when finding the code that owns a behaviour.

| Area | Where |
|---|---|
| Foundation: settings, db, crypto, bots | `core/src/scb_core/{settings,clock,redis_store}.py`, `db/`, `crypto/`, `bots/` |
| Widget and loader | `widget/` |
| Ingestion | `worker/`, `core/src/scb_core/screening/`, `knowledge/embedding.py`, `knowledge/models.py` |
| Deploy and release | `api/Dockerfile`, `dashboard/Dockerfile`, `dashboard/nginx.conf`, `deploy/`, `.github/workflows/release.yml` |
| Public gateway | `core/src/scb_core/abuse/`, `request_log.py`, `api/src/scb_api/public/`, `security/`, `templates/`, `cli.py` |
| Answer pipeline | `core/src/scb_core/llm/`, `pipeline/`, `knowledge/retrieval.py`, `knowledge/images.py` |
| Admin API and dashboard | `api/src/scb_api/admin/`, `dashboard/` |
| Documentation | `docs/`, `mkdocs.yml`, `.github/workflows/docs.yml` |

Tests live beside each package: `core/tests/<area>/`, `api/tests/<area>/`, `worker/tests/`.
