# Local development

## Dev services

`deploy/compose.dev.yaml` runs only what the tests and local apps need. It is never used in production.

| Service | Image | Host address | Credentials |
|---|---|---|---|
| Postgres | `pgvector/pgvector:pg17` | `127.0.0.1:55432` | user `scb`, password `scb`, database `scb_test` |
| Redis | `redis:8-alpine` | `127.0.0.1:56379` | none |

```bash
docker compose -f deploy/compose.dev.yaml up -d
```

## Install

```bash
uv sync --all-packages       # core, api and worker plus the dev group (what CI runs, with --locked)
uv sync --only-group docs    # just the documentation tools
```

Add a dependency to one package:

```bash
uv add --package scb-core <pkg>      # or scb-api, scb-worker
```

Never edit `uv.lock` by hand.

## Run the apps against dev services

Export the settings the apps need (all names are in [Environment variables](../configuration/environment.md)):

```bash
export ENVIRONMENT=development
export DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test
export REDIS_URL=redis://localhost:56379/0
export APP_MASTER_KEY=$(python -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())")
export CHAT_DOMAIN=localhost
export MEDIA_DIR=$PWD/.media                          # the default /data/media is not writable on a laptop
export TURNSTILE_SITE_KEY=1x00000000000000000000AA      # Cloudflare's always-pass test key
export TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA
```

```bash
uv run scb-api migrate
uv run scb-api serve admin --host 127.0.0.1 --port 8081
uv run scb-api serve public --host 127.0.0.1 --port 8080
uv run scb-worker download-models --target ./models   # once, Docling, OCR and embedding models
uv run scb-worker run
```

The worker reads `DOCLING_ARTIFACTS_PATH` and `HF_HOME` (printed by `download-models`) to find the models, and tunes its loop with `WORKER_CONCURRENCY`, `WORKER_JOB_TIMEOUT_S` and `WORKER_THREADS` (see [Environment variables](../configuration/environment.md#worker-tunables)). The public app loads the embedding model on the first chat message, so that first reply is slower.

!!! note "Trusted IP header"
    The public app reads the visitor IP only from `CF-Connecting-IP`. Locally, send that header yourself (a browser extension or a small reverse proxy), or use the test fixtures, which do it for you.

`ENVIRONMENT=development` enables the admin API's `/docs`, `/redoc` and `/openapi.json`.

## Widget and dashboard

```bash
cd widget && npm install && npm run build    # the widget has no dev server: it builds loader.js and widget.js
cd dashboard && npm install && npm run dev   # Vite dev server
```

The widget bundle (`loader.js`, `widget/widget.js`, `widget/widget.css`) is served from `scb_api/static/`, which the API image fills at build time. Without it the embed page has no scripts, so for local chat copy the `dist` output of `widget/` into `api/src/scb_api/static/` (the loader goes to `static/loader.js`; everything in `dist/widget/`, including the `chunk-*.js` diagram chunks, goes to `static/widget/`). The dashboard build goes into the dashboard nginx image. See the Dockerfiles.

## Build the docs

```bash
uv run --only-group docs mkdocs serve             # live reload at http://127.0.0.1:8000
NO_MKDOCS_2_WARNING=1 uv run --only-group docs mkdocs build --strict    # what CI runs
```

## Local Turnstile

Cloudflare publishes dummy site and secret keys that always pass (and always fail) for testing. Use them with `ENVIRONMENT=development`. Never use them in production.

## Resetting

```bash
docker compose -f deploy/compose.dev.yaml down -v   # wipes dev Postgres and Redis
```
