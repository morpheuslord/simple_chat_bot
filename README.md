# Simple Chat Bot

A self-hosted, source-locked website chatbot. You feed each bot your own
documents and pages, and it answers only from them, as a friendly technical
salesperson. It is embedded with one script tag and locked to the origins you
allow. Abuse protection (Cloudflare Turnstile, per-IP scoring, bans) is built in.

## Architecture

```
Internet -> Cloudflare (Turnstile, optional WAF) -> tunnel chat.<domain>
         -> api-public :8080  (loader, embed page, session, chat, media)
                |-> Redis, Postgres (pgvector), LLM providers (outbound)
worker       ingestion (Docling + OCR, chunk, screen, embed), crawls, retention
dashboard    nginx + React SPA -> /api -> api-admin :8081 (private by default)
```

- `api-public` is the only service the tunnel can reach. It has no published port.
- The dashboard is published on `127.0.0.1` only unless you change `DASHBOARD_BIND`.
- Admin routes exist only in the `api-admin` process.

Images (multi-arch amd64 and arm64) on GHCR:

- `ghcr.io/morpheuslord/simple-chat-bot-api`
- `ghcr.io/morpheuslord/simple-chat-bot-worker`
- `ghcr.io/morpheuslord/simple-chat-bot-dashboard`

## Quick start (Komodo)

1. Create a stack pointing at `deploy/compose.yaml` (or paste the file from the
   latest release).
2. Fill the environment from `deploy/.env.example`. At minimum:
   `APP_MASTER_KEY`, `POSTGRES_PASSWORD`, `CHAT_DOMAIN`, `TUNNEL_TOKEN`,
   `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`, `ADMIN_BOOTSTRAP_EMAIL`,
   `ADMIN_BOOTSTRAP_PASSWORD`.
3. Set up the tunnel and Turnstile: [deploy/cloudflared/README.md](deploy/cloudflared/README.md).
4. Deploy. Open the dashboard at `http://127.0.0.1:8090`, sign in, create a bot,
   add sources, and copy the loader snippet:

```html
<script src="https://chat.example.com/loader.js" data-bot="b_xxxx" async></script>
```

Nothing is built on the homelab; Komodo only pulls images. All data lives in
host folders under `SCB_DATA_DIR` (default `/root/simple_bot_data`), and
`api-admin` runs the database migrations before it starts serving. Upgrading
from 0.1.0 means moving the old named volumes into that folder first; see
[docs/operations/upgrades.md](docs/operations/upgrades.md). Details in
[docs/operations.md](docs/operations.md).

## Local development

```bash
docker compose -f deploy/compose.dev.yaml up -d   # Postgres :55432, Redis :56379
uv sync                                            # Python workspace
uv run pytest
```

See the build contract and design spec under `docs/superpowers/`.

## Links

- [Operations guide](docs/operations.md)
- [Cloudflare setup](deploy/cloudflared/README.md)
- [Design spec](docs/superpowers/specs/2026-12-09-source-locked-chatbot-design.md)
