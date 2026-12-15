<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/lockup-dark.svg">
    <img src="brand/lockup-light.svg" alt="Simple Chat Bot" width="300">
  </picture>
</p>

# Simple Chat Bot

Simple Chat Bot is a self-hosted chatbot for your website that answers only from
the documents and pages you give it. You upload files or point it at your site,
it reads and indexes them, and visitors get answers that cite the sources they
came from. If the answer isn't in your material, the bot says so instead of
making something up. You add it to any site with one script tag, lock it to the
origins you allow, and run the whole thing with Docker Compose on your own
server, behind a Cloudflare Tunnel.

## Features

- **Answers from your sources only.** Each reply is checked against the passages
  it used, and the widget shows numbered sources.
- **Bring your own content.** PDF (scanned pages too, through OCR), Word,
  PowerPoint, Excel, CSV, Markdown, HTML, text and images, plus a crawler for
  your own site. New content is screened, and anything doubtful waits for your
  review.
- **One script tag to embed.** A small widget that loads nothing extra on your
  pages, with its colours, greeting, launcher and position set per bot.
- **Several bots, one install.** Each bot has its own knowledge, allowed
  origins, model and limits.
- **Choose your models.** Bring keys for the LLM providers you use; the
  dashboard tracks cost per request.
- **Abuse protection built in.** Cloudflare Turnstile, origin checks, per-IP
  scoring, rate limits and graded bans: off-topic or curious questions can slow
  a visitor down but never ban them, a ban needs evidence of tampering or
  repeated hostile messages, and a mistaken ban can be lifted with one click.
- **An admin console** for bots, knowledge, requests, bans, test sets, users and
  costs, with roles, two-factor sign-in with recovery codes, and a list of your
  signed-in sessions.
- **Remote console on its own domain** through a separate Cloudflare Tunnel,
  behind Cloudflare Access, set up from the dashboard.

## Quick start (about 5 minutes)

You need a Linux server with Docker and Docker Compose, a domain on Cloudflare,
and a Cloudflare Tunnel token and Turnstile keys for your chat hostname (see
[Cloudflare setup](docs/getting-started/cloudflare.md)).

1. Get the compose file and the example settings:

   ```bash
   git clone https://github.com/morpheuslord/simple_chat_bot.git
   cd simple_chat_bot/deploy
   cp .env.example .env
   ```

2. Edit `.env`. At minimum, set:

   | Setting | What to put there |
   | --- | --- |
   | `SCB_DATA_DIR` | Folder for all data (database, Redis, media), e.g. `./data` or an absolute path. Required. |
   | `APP_MASTER_KEY` | Base64 of 32 random bytes (the command is in `.env.example`). Back it up. |
   | `POSTGRES_PASSWORD` | A long random password. |
   | `CHAT_DOMAIN` | The chat hostname, e.g. `chat.example.com`. |
   | `TUNNEL_TOKEN` | The chat tunnel's token. |
   | `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | Your Turnstile widget keys. |
   | `ADMIN_BOOTSTRAP_EMAIL`, `ADMIN_BOOTSTRAP_PASSWORD` | The first admin account. Remove the password after the first start. |

3. Start it:

   ```bash
   docker compose up -d
   docker compose logs -f api-admin   # wait for the migrations, then the app starts
   ```

4. Open the dashboard at `http://127.0.0.1:8090` on the server (or through an
   SSH tunnel), sign in, add a provider, create a bot, add sources, and copy
   the loader snippet onto your site:

   ```html
   <script src="https://chat.example.com/loader.js" data-bot="b_xxxx" async></script>
   ```

The full walk-through is in [Getting started](docs/getting-started/index.md).

## How it fits together

Two Cloudflare Tunnels, each with one job. The chat tunnel only reaches the
public API. The console tunnel, which stays idle until you turn it on, only
reaches the dashboard, on its own domain behind Cloudflare Access. No service
has a port published to the internet.

```
 Visitors: chat.example.com
     |
     v
 Cloudflare (Turnstile, WAF) ---- chat tunnel ----> cloudflared ---> api-public :8080
                                                                     loader, chat, media
                                                                          |
                                                                          v
                                                               Postgres + pgvector, Redis
                                                                          ^
 You: console.example.com                                                 |
     |                                                                    |
     v                                                                    |
 Cloudflare Access ------------- console tunnel --> console-tunnel        |
                                                         |                |
                                                         v                |
                                                    dashboard :8088 ---> api-admin :8081
                                                    dashboard :8080 <--- you on the LAN or
                                                                         localhost (:8090)

 worker: ingestion (OCR, chunking, screening, embedding), crawls, retention
```

- `api-public` serves the widget and the chat. It has no admin routes.
- `api-admin` serves the dashboard's API and runs the database migrations
  before it starts.
- The dashboard listens on 8080 for local use (published on `127.0.0.1:8090`
  by default, see `DASHBOARD_BIND`) and on 8088 for the console tunnel only.
  Port 8088 is never published on the host.
- The console tunnel is a separate tunnel with its own hostname. Set its
  domain and token in `.env` (`CONSOLE_DOMAIN`, `CONSOLE_TUNNEL_TOKEN`) or in
  the dashboard under **Access and security**. Values from `.env` win and lock
  those fields. A token pasted in the dashboard is stored sealed in the
  database. You turn remote access on in the dashboard, and the page checks
  the connector, domain, Access and cookies for you. See [Remote console](docs/getting-started/remote-console.md).

Images (amd64 and arm64) are on GHCR:
`ghcr.io/morpheuslord/simple-chat-bot-api`, `-worker` and `-dashboard`.

## Security model

- **Separate public and admin processes.** Admin routes exist only in
  `api-admin`, which the chat tunnel cannot reach.
- **Locked embeds.** A bot answers only on the origins you allow, after a
  Turnstile check, with per-IP scoring, rate limits and automatic bans that
  need hard evidence. A monitor mode shows who would be banned without banning
  anyone.
- **Source-locked answers.** Bots answer only from approved, screened chunks,
  and each answer is checked against its sources.
- **Admin sign-in.** Argon2id passwords, optional TOTP with one-time recovery
  codes, throttled sign-in, roles (owner, editor, viewer or custom), CSRF
  protection and hashed session tokens.
- **Sessions you control.** By default a session ends after 30 minutes idle or
  12 hours in total. You can see each signed-in device and sign out any of
  them, or all but the current one.
- **Console behind Access.** Requests through the console tunnel are refused
  while remote access is off and need a valid Cloudflare Access token when
  Access is set. The local listener strips Cloudflare and route headers, so
  nothing on your network can pose as a console request, and client addresses
  are read from proxy headers only when they come from trusted proxies.
- **Secrets sealed at rest.** Provider keys and the console tunnel token are
  encrypted with keys derived from `APP_MASTER_KEY`.

More in the [threat model](docs/concepts/threat-model.md) and the
[network layout](docs/architecture/network.md).

## Documentation

- [Getting started](docs/getting-started/index.md):
  [Docker Compose](docs/getting-started/docker-compose.md),
  [Cloudflare](docs/getting-started/cloudflare.md),
  [remote console](docs/getting-started/remote-console.md),
  [first bot](docs/getting-started/first-bot.md),
  [embedding](docs/getting-started/embedding.md)
- [Configuration](docs/configuration/index.md) and the
  [environment reference](docs/configuration/environment.md)
- [Dashboard guide](docs/dashboard/index.md)
- [Knowledge and ingestion](docs/knowledge/index.md)
- [Operations](docs/operations.md): [upgrades](docs/operations/upgrades.md),
  [backup and restore](docs/operations/backup-restore.md),
  [troubleshooting](docs/operations/troubleshooting.md)
- [Architecture](docs/architecture/index.md) and [concepts](docs/concepts/index.md)
- [Admin API](docs/admin-api.md) and [public API](docs/api/index.md)
- [Brand guide](brand/README.md)
- [Changelog](CHANGELOG.md)

## Development

```bash
docker compose -f deploy/compose.dev.yaml up -d   # Postgres :55432, Redis :56379
uv sync --all-packages                             # Python workspace
uv run pytest
cd dashboard && npm ci && npm test                 # the same in widget/
```

See [Local development](docs/development/local-dev.md) and
[Testing](docs/development/testing.md).
