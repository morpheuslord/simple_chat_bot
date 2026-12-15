# Environment variables

Set these in the `.env` file next to `compose.yaml`, or in your compose manager's environment settings. The template is `env.example` on the release (`deploy/.env.example` in the repository).

## Application settings

Read by `scb_core.settings.AppSettings` in every app container.

| Variable | Required | Default | Description |
|---|:---:|---|---|
| `ENVIRONMENT` | no | `production` | `production`, `development` or `test` (case does not matter). Outside production the admin API serves `/docs`, `/redoc` and `/openapi.json`, and `http://localhost` bot origins are honoured. The public API never serves docs. |
| `DATABASE_URL` | yes | built by compose | Must start with `postgresql+asyncpg://`. Compose builds `postgresql+asyncpg://scb:<password>@postgres:5432/scb` from `POSTGRES_PASSWORD` and sets it for every app container. |
| `REDIS_URL` | yes | set by compose to `redis://redis:6379/0` | Must start with `redis://`, `rediss://` or `unix://`. |
| `APP_MASTER_KEY` | yes | none | Base64 of 32 random bytes. All sub-keys derive from it with HKDF-SHA256, one per purpose. |
| `CHAT_DOMAIN` | yes | none | Public chat hostname, host only: `chat.example.com`. Must match the tunnel hostname and the Turnstile widget hostname. |
| `TURNSTILE_SITE_KEY` | yes | none | Public Turnstile key. Sent to browsers. |
| `TURNSTILE_SECRET_KEY` | yes | none | Turnstile secret. Used server-side for siteverify. |
| `RETENTION_DAYS` | no | `30` | Days to keep request logs and visitor messages (1 to 3650). |
| `MEDIA_DIR` | no | `/data/media` | Where uploads (logos, bubble icons, knowledge source files) and extracted images live. Backed by the `media/` folder under `SCB_DATA_DIR`, shared by `api-public`, `api-admin` and `worker`. Compose fixes it to `/data/media`. |
| `ADMIN_BOOTSTRAP_EMAIL` | first start | none | Email of the first admin. Set together with the password or the app refuses to start. |
| `ADMIN_BOOTSTRAP_PASSWORD` | first start | none | Password of the first admin (at least 12 characters). Remove after first login. |
| `CF_ACCESS_TEAM_DOMAIN` | no | none | Cloudflare Access team domain, such as `yourteam.cloudflareaccess.com`. Set together with `CF_ACCESS_AUD`. Passed to `api-admin` only. Set here, Access applies to every dashboard request, local ones too, and locks the fields on the [remote console](../getting-started/remote-console.md) form. Leave both empty to enter them in the dashboard instead. |
| `CF_ACCESS_AUD` | no | none | Cloudflare Access application AUD tag. |
| `CONSOLE_DOMAIN` | no | none | Hostname of the [remote console](../getting-started/remote-console.md), host only: `console.example.com`. Must be different from `CHAT_DOMAIN`. Passed to `api-admin` and `console-tunnel`. Set here, it locks the console domain field in the dashboard. Leave empty to enter it in the dashboard instead. With `CONSOLE_TUNNEL_TOKEN` also set, remote access is on by default until it is turned off in the dashboard (see `CONSOLE_TUNNEL_TOKEN`). |
| `CONSOLE_TUNNEL_TOKEN` | no | none | Token of the console tunnel, run by the `console-tunnel` service (plain `cloudflared`, which reads it only from here). A secret: the API never returns it. Passed to `api-admin` and `console-tunnel`. Required by compose while the `console-tunnel` service is in it. With `CONSOLE_DOMAIN` also set, remote access is on by default: console requests are accepted without pressing Save in the dashboard, and api-admin logs one line at startup saying so. Turning it off (or on) in the dashboard is saved and wins over this default, also after restarts. |
| `ABUSEIPDB_API_KEY` | no | none | [AbuseIPDB](https://www.abuseipdb.com/account/api) API key for the dashboard's IP lookups on the request log and bans (see [IP lookups](../dashboard/settings.md#ip-lookups-abuseipdb)). A secret: the API only ever shows its last four characters. Passed to `api-admin` only. Set here, it wins over a key saved in the dashboard. Leave empty to paste the key in the dashboard instead, or to leave lookups off. Lookups only: nothing is ever reported to AbuseIPDB. |
| `DASHBOARD_BIND` | no | `127.0.0.1` | Also a field of `AppSettings`, but only compose uses it (see below). |
| `PUBLIC_TRUSTED_PROXIES` | no | loopback and private ranges | Comma-separated networks allowed to tell `api-public` the visitor's address (`CF-Connecting-IP`, else `X-Forwarded-For`). The default (`127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, ::1/128, fc00::/7`) covers the `cloudflared` container on the compose network. Empty trusts nothing. The default compose file does not pass it; add it to `api-public`'s `environment` in an override file to narrow it, for example to your compose network's subnet. |
| `ADMIN_TRUSTED_PROXIES` | no | loopback and private ranges | The same for `api-admin`, whose caller is the dashboard's nginx. Same format and default, and also not passed by the default compose file. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | none | Enables OpenTelemetry tracing to an OTLP backend. Message content is excluded. The default compose file does not pass it; add it to the services' `environment` to use it. |
| `HF_HUB_OFFLINE` | no | `1` | Set by compose. Forces the embedding model to load from the image, never the network. |

## Compose-only variables

Used by `compose.yaml`, not by the application.

| Variable | Required | Default | Description |
|---|:---:|---|---|
| `SCB_VERSION` | yes, in practice | set it in `.env` | Image tag for the three app images. Set an exact version such as `1.0.0`, so an upgrade happens only when you change it. `edge` follows `main` and is for testing only. |
| `SCB_DATA_DIR` | yes | none | Host folder for all persistent data, for example `./data` or an absolute path. A relative path is relative to `compose.yaml`. Compose bind-mounts `postgres/`, `redis/` and `media/` from it, and Docker creates them on first start. Back this folder up. |
| `POSTGRES_PASSWORD` | yes | none | Password for the bundled Postgres user `scb`. |
| `TUNNEL_TOKEN` | yes | none | Token of the chat tunnel, run by the `cloudflared` service. The remote console has its own tunnel and token, `CONSOLE_TUNNEL_TOKEN`. |
| `DASHBOARD_BIND` | no | `127.0.0.1` | Host address the dashboard publishes on. Use a LAN IP to reach it from your network. |
| `DASHBOARD_PORT` | no | `8090` | Host port for the dashboard. |
| `CONSOLE_BIND` | no | `127.0.0.1` | Host address the dashboard's console listener (container port 8088) publishes on. Set it to the host's LAN IP so the console tunnel can reach it. Never a public address: everything that arrives there counts as a console request, and that listener trusts `CF-Connecting-IP`. |
| `CONSOLE_PORT` | no | `8095` | Host port for the console listener. The console hostname in Cloudflare points at `http://<CONSOLE_BIND>:<CONSOLE_PORT>`. Must differ from `DASHBOARD_PORT` when both bind the same address, or the dashboard fails to start with "port is already allocated". |
| `PUBLIC_API_PORT` | no | `8080` | Host port for `api-public`, for testing on the host. Visitors use the chat tunnel, so keep this port closed to the internet. It is published on every host address, and a machine on your private network that reaches it directly is inside the default `PUBLIC_TRUSTED_PROXIES`, so it can claim any visitor address. Firewall the port if you don't trust your network. |
| `WORKER_THREADS` | no | `2` | Compose sets the worker's `OMP_NUM_THREADS` to this value (threads for the embedding model and OCR runtime). Keep it at or below the host's CPU count. |
| `WORKER_PAGE_IMAGES` | no | `false` | Forwarded to the worker. See the table below. |
| `WORKER_DOCUMENT_TIMEOUT_S` | no | `1200` | Forwarded to the worker. See the table below. |
| `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S` | no | `6` | Forwarded to the worker. See the table below. |

## Worker tunables

Read by the worker process itself (`scb_worker.app.WorkerSettings`), not by the API. The compose file forwards only `WORKER_PAGE_IMAGES`, `WORKER_DOCUMENT_TIMEOUT_S` and `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S`. To change another one, add it to the `worker` service's `environment` in `compose.yaml` or an override file.

| Variable | Default | Description |
|---|---|---|
| `WORKER_CONCURRENCY` | `1` | How many ingestion jobs run at once (1 to 8). More jobs need more memory. |
| `WORKER_JOB_TIMEOUT_S` | `3600` | Hard limit for one job, in seconds. A job that runs longer is stopped and its source is marked `failed` ("Ingestion took too long and was stopped."). |
| `WORKER_DOCUMENT_TIMEOUT_S` | `1200` | Base seconds any document may spend converting (all of a PDF's passes together). A PDF also gets `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S` for each page, and the total is capped at 75% of `WORKER_JOB_TIMEOUT_S`. A document that runs out fails with a message naming the setting to raise. The base must fit under that cap, or the worker refuses to start. See [OCR and images](../knowledge/ocr-and-images.md). |
| `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S` | `6` | Extra conversion seconds for each PDF page, so a 188-page manual gets 1200 + 6 × 188 = 2328 s. 0 turns the per-page allowance off. |
| `WORKER_THREADS` | `4` | Threads Docling uses for layout, tables and OCR. Compose's own `WORKER_THREADS` variable sets `OMP_NUM_THREADS` instead, and is not forwarded under this name. |
| `WORKER_PAGE_IMAGES` | `false` | Keep a JPEG of each PDF page that has text, so answers can show the page. Every image waits for approval, so with this on every PDF lands in the review queue. |
| `WORKER_CONTEXTUAL_RETRIEVAL` | `false` | Reserved: an LLM-written context line per chunk. No model is wired yet, so turning it on only logs a warning. |
| `WORKER_LLM_RELATIONS` | `false` | Reserved: model-extracted relations for the [knowledge graph](../knowledge/ontology.md). No model is wired yet, so turning it on only logs a warning. The deterministic graph is always built. |
| `WORKER_RECRAWL_CHECK_S` | `300` | How often the worker looks for URL and crawl sources whose `recrawl_every_hours` has passed. |
| `WORKER_RETENTION_CHECK_S` | `3600` | How often the retention cleanup runs. |
| `WORKER_PRICE_CHECK_S` | `3600` | How often the worker checks whether the model price list is due for a refresh. |
| `WORKER_PRICE_REFRESH_S` | `86400` | How old the downloaded price list may get before the worker fetches a new one. Turn automatic price updates off in the dashboard (Providers & pricing), not here. |

The worker image also sets `DOCLING_ARTIFACTS_PATH=/opt/models/docling`, `HF_HOME=/opt/models/huggingface` and `HF_HUB_OFFLINE=1`, so it runs offline. `scb-worker download-models` (used while the image is built) reads `SCB_MODELS_DIR` as the default for `--target`.

## Which container gets which

```mermaid
flowchart LR
    ENV["Stack environment"]
    ENV --> PUB["api-public<br/>app env"]
    ENV --> ADM["api-admin<br/>app env + bootstrap + Access + console"]
    ENV --> CTN["console-tunnel<br/>app env + console"]
    ENV --> WRK["worker<br/>app env + OMP_NUM_THREADS"]
    ENV --> PG["postgres<br/>POSTGRES_*"]
    ENV --> CFD["cloudflared<br/>TUNNEL_TOKEN"]
    ENV --> DIR["postgres, redis, api-*, worker<br/>SCB_DATA_DIR mounts"]
```

`ADMIN_BOOTSTRAP_*`, `CF_ACCESS_*` and `ABUSEIPDB_API_KEY` are passed only to `api-admin`. `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN` are passed to `api-admin` and `console-tunnel`. `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` are required by compose, but the app starts without them: the embed page then has no site key and verification answers `503 unavailable`.

## Generating values

```bash
# APP_MASTER_KEY
python -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"

# POSTGRES_PASSWORD
python -c "import secrets;print(secrets.token_urlsafe(24))"
```

## Validation at startup

The apps refuse to start when a required variable is missing or malformed (for example a master key that is not 32 bytes of base64, a `CHAT_DOMAIN` with a scheme or path, or only one of a paired setting). `scb-api` prints the problem field names without their values. Compose also refuses to start with a message such as `set TUNNEL_TOKEN` for required compose variables.

## What the dashboard shows

The Settings page shows read-only information from the environment: the chat domain, retention days, the Turnstile site key, and whether the Turnstile secret, the master key and Cloudflare Access are set. It never shows a secret.
