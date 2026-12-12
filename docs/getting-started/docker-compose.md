# Deploy with Docker Compose

The stack is one compose file, `deploy/compose.yaml`, that pulls prebuilt
images from GitHub Container Registry. Nothing is built on your host.

## 1. Get the two files

Use the files attached to the GitHub Release you want to run:
`compose.yaml` and `env.example`. Their `SCB_VERSION` already defaults to that
release, so a later change on `main` can never alter your running stack.

```bash
mkdir -p ~/simple-chat-bot && cd ~/simple-chat-bot
# download compose.yaml and env.example from the release page, then:
cp env.example .env
```

You can also work from a checkout of the repository: the same files are in
`deploy/`. Run every command below from the folder that holds `compose.yaml`.

## 2. Fill in `.env`

At minimum:

| Variable | Value |
|---|---|
| `SCB_VERSION` | `1.0.0` (pin an exact version) |
| `CHAT_DOMAIN` | `chat.example.com` |
| `APP_MASTER_KEY` | base64 of 32 random bytes (command below) |
| `POSTGRES_PASSWORD` | a long random password |
| `TUNNEL_TOKEN` | the chat tunnel token, from [Cloudflare setup](cloudflare.md) |
| `TURNSTILE_SITE_KEY` | from Turnstile |
| `TURNSTILE_SECRET_KEY` | from Turnstile |
| `ADMIN_BOOTSTRAP_EMAIL` | your admin email |
| `ADMIN_BOOTSTRAP_PASSWORD` | a strong first password |

```bash
python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"   # APP_MASTER_KEY
python3 -c "import secrets;print(secrets.token_urlsafe(32))"                                    # POSTGRES_PASSWORD
```

Everything else has a safe default. The complete list is in
[Environment variables](../configuration/environment.md).

!!! warning "Secrets stay out of Git"
    Never commit the real `.env`. Back up `APP_MASTER_KEY` somewhere safe: without
    it, stored provider keys can't be read. The dashboard shows only whether a
    secret is set, never its value.

## 3. Where the data lives

All persistent data sits in plain host folders under `SCB_DATA_DIR`. The
default is `./data`, next to `compose.yaml`:

| Folder | Used by | Holds |
|---|---|---|
| `postgres/` | `postgres` | the database |
| `redis/` | `redis` | cache, queue and rate-limit state (append-only file) |
| `media/` | `api-public`, `api-admin`, `worker` | logos, bubble icons, uploaded knowledge files, extracted images |

You do not need to create them. Docker creates missing folders on first start,
Postgres and Redis fix the ownership of their own folder, and `api-admin` hands
`media/` to the app user (uid `10001`) before it does anything else. Back up
the whole folder together with `APP_MASTER_KEY`, see
[Backup and restore](../operations/backup-restore.md).

!!! note "Upgrading from 0.x?"
    Before 1.0.0 the default was `/root/simple_bot_data`. If your data is there,
    set `SCB_DATA_DIR=/root/simple_bot_data` in `.env` before you deploy 1.0.0,
    or the stack starts on empty folders. See [Upgrades](../operations/upgrades.md).

## 4. Start it

```bash
docker compose pull
docker compose up -d
docker compose logs -f api-admin    # "database is up to date", then the app starts
```

The services come up in dependency order:

1. `postgres` and `redis` become healthy.
2. `api-admin` starts, upgrades the database to the latest schema, then begins
   serving and turns healthy. It is the only container that runs migrations.
3. `api-public`, `worker`, `dashboard` and `console-tunnel` start once
   `api-admin` is healthy.
4. `chat-tunnel` starts after `api-public`.

If the stack stops at `api-admin`, read its logs. The usual causes are a wrong
`POSTGRES_PASSWORD` against an existing database, a failed migration, or a
missing variable (compose prints `set X`). A first start can take a minute or
two; the health check allows three minutes before it counts failures.

The [flow page](../flows/compose-deploy.md) draws the same order.

## 5. Check health

```bash
docker compose ps
```

All eight services should be `running`, and `healthy` where they have a check.
`chat-tunnel` and `console-tunnel` have none: running is enough. With remote
access off (the default), `console-tunnel` idles and opens no connection.
Nothing is left in an `exited` state.

For a fuller check, run the smoke test from a checkout of the repository:

```bash
CHAT_URL=https://chat.example.com ENV_FILE=deploy/.env ./deploy/smoke/smoke.sh
```

## 6. Reach the dashboard

Only the dashboard publishes a host port, by default on loopback:

```
http://127.0.0.1:8090
```

To reach it from another machine on your network, set `DASHBOARD_BIND` to the
host's LAN address, then read the note on
[the dashboard over LAN http](../operations/troubleshooting.md#dashboard-over-lan-http).
To reach it from anywhere, do not publish the port further: turn on the
[remote console](remote-console.md), which runs through its own Cloudflare
tunnel behind Cloudflare Access.

## Using a compose manager

Any tool that runs compose files (Komodo, Portainer, Dockge and others) works
the same way: give it `compose.yaml` and paste the contents of your `.env` into
its environment settings. Use the project name it shows wherever these docs
write `docker compose -p <project>`; plain `docker compose` in the folder uses
`scb`.

## What the stack contains

See [Components](../architecture/components.md) and
[Network layout](../architecture/network.md).
