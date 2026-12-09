# Process roles

One API image starts in one of three roles. A separate, heavier worker image handles ingestion.

```mermaid
flowchart LR
    IMG["simple-chat-bot-api image<br/>ENTRYPOINT scb-api"]
    IMG -->|"serve public --port 8080"| PUB["public role"]
    IMG -->|"serve admin --port 8081"| ADM["admin role"]
    IMG -->|"migrate"| MIG["migrate role<br/>runs, then exits"]
    WIMG["simple-chat-bot-worker image<br/>ENTRYPOINT scb-worker"] -->|"run"| WRK["worker<br/>consumer + scheduler"]
```

## Entrypoints

| Command | What it does |
|---|---|
| `scb-api serve public` or `serve admin` `[--host H] [--port P]` | Run one app (defaults `127.0.0.1:8080`). Access logs are off, so media signatures in query strings are never logged. Compose uses `--host 0.0.0.0` with port 8080 for `public` and 8081 for `admin` |
| `scb-api migrate` | Alembic upgrade to head, then exit |
| `scb-api healthcheck [--host H] [--port P]` | `GET /healthz` on the local app (defaults `127.0.0.1:8080`). Exit 0 on `200`, 1 otherwise (used by Docker) |
| `scb-api bots create --name ... --origin ... [--origin ...]` | Create a bot (with default config) from the CLI and print its public ID. `--origin` is required and repeatable |
| `scb-worker run` | Job consumer, scheduler and heartbeat |
| `scb-worker download-models [--target DIR]` | Build time only: fetch Docling, OCR and embedding models into `DIR` (default `/opt/models`, or `SCB_MODELS_DIR`) so runtime is offline |
| `scb-worker healthcheck` | Exit 0 when the worker's heartbeat is fresh, 1 otherwise (used by Docker) |

## `public`

- Contains **only** the routes in the [Public API](../api/public.md).
- Admin routes are not mounted in this process at all.
- Serves `loader.js`, the embed page, widget assets, session, chat and signed media.
- No OpenAPI or `/docs` routes. Every unknown path returns 404 with no body.
- The port is not published to the host.

## `admin`

- The dashboard's backend. Serves `/api/v1` (see [Admin API](../admin-api.md)).
- Never routed by the tunnel by default.
- With `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` set, it also verifies the `Cf-Access-Jwt-Assertion` header.
- `/docs`, `/redoc` and `/openapi.json` exist only when `ENVIRONMENT` is not `production`.
- `GET /healthz` (outside `/api/v1`) is the container health check and needs no login.

## `migrate`

A one-shot service. The compose file makes `api-public`, `api-admin` and `worker` wait on `service_completed_successfully` for it. If it fails, nothing else starts. Read its logs first.

## The worker

A separate image because it needs Docling, OCR and their models (several GB). Keeping it separate means the internet-facing API image stays small and has fewer dependencies to attack.

The worker runs three things in one process:

- a **job consumer** pulling ingestion and crawl jobs from the Redis queue
- a **scheduler** for periodic jobs: a re-crawl check (every 5 minutes, queues URL and crawl sources whose `recrawl_every_hours` has passed) and the retention cleanup (every hour)
- a **heartbeat** that refreshes a Redis key every 15 seconds, which the container health check reads

Signing keys are not rotated here. The API processes rotate them lazily (see [Key rotation](../operations/key-rotation.md)).

It has CPU (`WORKER_CPUS`), thread (`WORKER_THREADS`) and memory (`WORKER_MEMORY`) limits so large scanned PDFs cannot starve the rest of the stack. The job loop is tuned with `WORKER_CONCURRENCY` and `WORKER_JOB_TIMEOUT_S` (see [Environment variables](../configuration/environment.md#worker-tunables)). `SIGTERM` stops claiming new jobs and gives running ones 25 seconds to finish.

## Health checks

| Service | Check |
|---|---|
| `postgres` | `pg_isready -U scb -d scb` every 5 s |
| `redis` | `redis-cli ping` every 5 s |
| `api-public` | image `HEALTHCHECK` calling `scb-api healthcheck --port 8080` every 30 s (the public `/healthz` only answers callers inside the stack) |
| `api-admin` | `scb-api healthcheck --port 8081` every 30 s |
| `dashboard` | image `HEALTHCHECK` fetches nginx's own `GET /healthz`, which returns `ok` |
| `worker` | image `HEALTHCHECK` calling `scb-worker healthcheck`, which exits 1 when the Redis heartbeat is older than 60 s |
