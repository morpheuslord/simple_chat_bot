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
| `scb-api serve public --host 0.0.0.0 --port 8080` | Internet-facing FastAPI app |
| `scb-api serve admin --host 0.0.0.0 --port 8081` | Dashboard's FastAPI app |
| `scb-api migrate` | Alembic upgrade to head, then exit |
| `scb-api healthcheck --port <p>` | Exit 0 if healthy, 1 if not (used by Docker) |
| `scb-api bots create --name ... --origin ...` | Create a bot from the CLI and print its public ID |
| `scb-worker run` | Job consumer and scheduler |
| `scb-worker download-models` | Build time only: fetch Docling, OCR and embedding models into the image so runtime is offline |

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

## `migrate`

A one-shot service. The compose file makes `api-public`, `api-admin` and `worker` wait on `service_completed_successfully` for it. If it fails, nothing else starts. Read its logs first.

## The worker

A separate image because it needs Docling, OCR and their models (several GB). Keeping it separate means the internet-facing API image stays small and has fewer dependencies to attack.

The worker runs two things in one process:

- a **job consumer** pulling ingestion and crawl jobs from the Redis queue
- a **scheduler** for periodic jobs: re-crawls, daily retention cleanup, daily signing-key rotation

It has CPU-thread (`WORKER_THREADS`) and memory (`WORKER_MEMORY`) limits so large scanned PDFs cannot starve the rest of the stack.

## Health checks

| Service | Check |
|---|---|
| `postgres` | `pg_isready -U scb -d scb` every 5 s |
| `redis` | `redis-cli ping` every 5 s |
| `api-public` | image `HEALTHCHECK` calling `scb-api healthcheck --port 8080` |
| `api-admin` | `scb-api healthcheck --port 8081` every 30 s |
| `dashboard` | `GET /healthz` returns `ok` |
