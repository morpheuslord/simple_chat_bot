# Environment variables

Set these in the Komodo stack environment (or a `.env` file next to `compose.yaml`). The template is `deploy/.env.example`.

## Application settings

Read by `scb_core.settings.AppSettings` in every app container.

| Variable | Required | Default | Description |
|---|:---:|---|---|
| `ENVIRONMENT` | no | `production` | `production`, `development` or `test`. Debug features and OpenAPI docs exist only outside production. |
| `DATABASE_URL` | yes | built by compose | `postgresql+asyncpg://scb:<password>@postgres:5432/scb`. Compose builds it from `POSTGRES_PASSWORD`. |
| `REDIS_URL` | yes | `redis://redis:6379/0` | Redis connection. |
| `APP_MASTER_KEY` | yes | none | Base64 of 32 random bytes. All sub-keys derive from it with HKDF-SHA256, one per purpose. |
| `CHAT_DOMAIN` | yes | none | Public chat hostname, host only: `chat.example.com`. Must match the tunnel hostname and the Turnstile widget hostname. |
| `TURNSTILE_SITE_KEY` | yes | none | Public Turnstile key. Sent to browsers. |
| `TURNSTILE_SECRET_KEY` | yes | none | Turnstile secret. Used server-side for siteverify. |
| `RETENTION_DAYS` | no | `30` | Days to keep request logs and visitor messages. |
| `MEDIA_DIR` | no | `/data/media` | Where uploaded and extracted images live. Backed by the shared `media` volume. |
| `ADMIN_BOOTSTRAP_EMAIL` | first start | none | Email of the first admin. |
| `ADMIN_BOOTSTRAP_PASSWORD` | first start | none | Password of the first admin. Remove after first login. |
| `CF_ACCESS_TEAM_DOMAIN` | no | none | Cloudflare Access team domain, such as `yourteam.cloudflareaccess.com`. Set together with `CF_ACCESS_AUD`. |
| `CF_ACCESS_AUD` | no | none | Cloudflare Access application AUD tag. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | none | Enables OpenTelemetry tracing to an OTLP backend. Message content is excluded. |
| `HF_HUB_OFFLINE` | no | `1` | Set by compose. Forces the embedding model to load from the image, never the network. |

## Compose-only variables

Used by `compose.yaml`, not by the application.

| Variable | Required | Default | Description |
|---|:---:|---|---|
| `SCB_VERSION` | no | `latest` (releases set it to the version) | Image tag for all three images: `0.1.0`, `0.1`, `latest` or `edge`. |
| `POSTGRES_PASSWORD` | yes | none | Password for the bundled Postgres user `scb`. |
| `TUNNEL_TOKEN` | yes | none | Cloudflare named tunnel token. |
| `DASHBOARD_BIND` | no | `127.0.0.1` | Host address the dashboard publishes on. Use a LAN IP to reach it from your network. |
| `DASHBOARD_PORT` | no | `8090` | Host port for the dashboard. |
| `WORKER_CPUS` | no | `2.0` | CPU limit for the worker container. |
| `WORKER_MEMORY` | no | `4g` | Memory limit for the worker container. |
| `WORKER_THREADS` | no | `2` | `OMP_NUM_THREADS` for embedding and OCR. Keep at or below `WORKER_CPUS`. |

## Which container gets which

```mermaid
flowchart LR
    ENV["Stack environment"]
    ENV --> PUB["api-public<br/>app env"]
    ENV --> ADM["api-admin<br/>app env + bootstrap + Access"]
    ENV --> WRK["worker<br/>app env + OMP_NUM_THREADS"]
    ENV --> MIG["migrate<br/>app env"]
    ENV --> PG["postgres<br/>POSTGRES_*"]
    ENV --> CFD["cloudflared<br/>TUNNEL_TOKEN"]
```

`ADMIN_BOOTSTRAP_*` and `CF_ACCESS_*` are passed only to `api-admin`.

## Generating values

```bash
# APP_MASTER_KEY
python -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"

# POSTGRES_PASSWORD
python -c "import secrets;print(secrets.token_urlsafe(24))"
```

## Validation at startup

The apps refuse to start when a required variable is missing or malformed (for example a master key that is not 32 bytes of base64). Compose also refuses to start with a message such as `set TUNNEL_TOKEN` for required compose variables.

## What the dashboard shows

The Settings page shows read-only information from the environment: the chat domain, retention days, the Turnstile site key, and whether the Turnstile secret, the master key and Cloudflare Access are set. It never shows a secret.
