# Process roles

One API image starts in one of two serving roles, runs the console tunnel, or runs a one-off command such as `migrate`. A separate, heavier worker image handles ingestion.

```mermaid
flowchart LR
    IMG["simple-chat-bot-api image<br/>ENTRYPOINT scb-api"]
    IMG -->|"serve public --port 8080"| PUB["public role"]
    IMG -->|"serve admin --migrate --port 8081"| ADM["admin role<br/>migrates first, then serves"]
    IMG -->|"migrate"| MIG["migrate command<br/>manual use, runs then exits"]
    WIMG["simple-chat-bot-worker image<br/>ENTRYPOINT scb-worker"] -->|"run"| WRK["worker<br/>consumer + scheduler"]
```

## Entrypoints

| Command | What it does |
|---|---|
| `scb-api serve public` or `serve admin` `[--migrate] [--host H] [--port P]` | Run one app (defaults `127.0.0.1:8080`). `--migrate` upgrades the database to head first and does not serve if that fails. Access logs are off, so media signatures in query strings are never logged. Compose uses `--host 0.0.0.0` with port 8080 for `public` and `--migrate` plus port 8081 for `admin`. Started as root, `serve` first hands `MEDIA_DIR` to the `app` user and drops root (see below) |
| `scb-api console-tunnel` | Run the remote console's tunnel supervisor (the `console-tunnel` service). See below |
| `scb-api migrate` | Alembic upgrade to head, then exit. Kept for manual use; compose no longer runs it as a service |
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
- Visitors reach it only through the chat tunnel. Compose also publishes it on the host (`PUBLIC_API_PORT`) for local testing.

## `admin`

- The dashboard's backend. Serves `/api/v1` (see [Admin API](../admin-api.md)).
- Never routed by the tunnel by default.
- With `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` set, it also verifies the `Cf-Access-Jwt-Assertion` header.
- `/docs`, `/redoc` and `/openapi.json` exist only when `ENVIRONMENT` is not `production`.
- `GET /healthz` (outside `/api/v1`) is the container health check and needs no login.

## Migrations

`api-admin` runs `serve admin --migrate`: it upgrades the database to head, then starts serving. `api-public`, `worker` and `dashboard` wait on `service_healthy` for `api-admin`, so the schema is current before they start and only one process ever runs Alembic. If the migration fails, `api-admin` exits without serving, never turns healthy, and nothing downstream starts. Read its logs first.

There used to be a one-shot `migrate` service. It exited with code 0 by design, which compose managers reported as an unhealthy stack, so 0.1.1 removed it. `scb-api migrate` still works for manual runs, for example `docker compose -p <project> exec api-admin scb-api migrate`.

## Starting as root, then dropping it

Host bind mounts arrive owned by root, but the app runs as `app` (uid/gid 10001 in both the API and worker images). So `api-admin` starts as root (`user: "0:0"` in `compose.yaml`) and `scb-api serve` does this before any database or network work:

1. Look up the `app` user. If it does not exist, refuse to run as root and exit 2.
2. Chown everything under `MEDIA_DIR` that `app` does not already own. Symlinks are changed themselves, never followed.
3. Drop supplementary groups, then switch gid and uid to `app` for good. From then on the process has no root rights.
4. If `MEDIA_DIR` is still not writable, exit 2 with the host command that fixes it: `chown -R 10001:10001 "$SCB_DATA_DIR/media"`.

Started as any other user (the `api-public` and `worker` containers, local development), none of this runs.

## `console-tunnel`

The api image also runs the remote console's connector: `scb-api console-tunnel`. It
serves no HTTP port and needs no inbound traffic.

- It reads the on/off switch that an owner saves under **Access and security**,
  and the tunnel token: `CONSOLE_TUNNEL_TOKEN` from the environment when set,
  else the sealed token saved there.
- While remote access is on, it runs the bundled `cloudflared` with that token, and
  restarts it when the settings change.
- While remote access is off, it stops `cloudflared` and idles.
- It publishes the connector's state to Redis, which the dashboard shows as the
  **Tunnel connector** check.

See [Remote console](../getting-started/remote-console.md).

## The worker

A separate image because it needs Docling, OCR and their models (several GB). Keeping it separate means the internet-facing API image stays small and has fewer dependencies to attack.

The worker runs three things in one process:

- a **job consumer** pulling ingestion and crawl jobs from the Redis queue
- a **scheduler** for periodic jobs: a re-crawl check (every 5 minutes, queues URL and crawl sources whose `recrawl_every_hours` has passed) the retention cleanup (every hour) and the model price refresh (checked every hour; downloads the genai-prices list once after start-up and then daily, unless automatic price updates are off; see [Pricing](../providers/pricing.md#automatic-updates))
- a **heartbeat** that refreshes a Redis key every 15 seconds, which the container health check reads

Signing keys are not rotated here. The API processes rotate them lazily (see [Key rotation](../operations/key-rotation.md)).

`WORKER_THREADS` caps the threads the embedding and OCR models use. The default compose file sets no CPU or memory limit on the container; add one in your own override file if the host runs other work. The job loop is tuned with `WORKER_CONCURRENCY` and `WORKER_JOB_TIMEOUT_S` (see [Environment variables](../configuration/environment.md#worker-tunables)). `SIGTERM` stops claiming new jobs and gives running ones 25 seconds to finish.

## Health checks

| Service | Check |
|---|---|
| `postgres` | `pg_isready -U scb -d scb` every 5 s |
| `redis` | `redis-cli ping` every 5 s |
| `api-public` | image `HEALTHCHECK` calling `scb-api healthcheck --port 8080` every 30 s (the public `/healthz` only answers callers inside the stack) |
| `api-admin` | `scb-api healthcheck --port 8081` every 30 s; every 5 s during a 180 s start period that covers the migrations |
| `dashboard` | image `HEALTHCHECK` fetches nginx's own `GET /healthz`, which returns `ok` |
| `worker` | image `HEALTHCHECK` calling `scb-worker healthcheck`, which exits 1 when the Redis heartbeat is older than 60 s |
| `console-tunnel` | none (the compose file turns off the api image's check, since this service serves no HTTP port); its connector state shows on **Access and security** |
| `cloudflared` | none; running is enough |
