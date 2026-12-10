# Komodo stack

Komodo pulls the images and runs `deploy/compose.yaml`. Nothing is built on your host.

## 1. Create the stack

1. In Komodo, add the repository as a resource (or paste the compose file from the latest GitHub Release).
2. Create a **Stack**:
    - **Run directory / compose path:** `deploy/compose.yaml`
    - **Git repo:** `github.com/morpheuslord/simple_chat_bot` (public), branch `main`, **or** a file-contents stack using `compose.yaml` from a release.
3. Pin the version you want (next step).

!!! tip "Prefer the release files for production"
    `compose.yaml` and `env.example` attached to a GitHub Release already default `SCB_VERSION` to that release. Using them means a Git change on `main` can never alter your running stack.

## 2. Environment

Paste the variables from `deploy/.env.example` into the stack's environment. At minimum:

| Variable | Value |
|---|---|
| `SCB_VERSION` | `0.1.1` |
| `SCB_DATA_DIR` | `/root/simple_bot_data` (the default; any host folder works) |
| `CHAT_DOMAIN` | `chat.example.com` |
| `APP_MASTER_KEY` | the base64 key you generated |
| `POSTGRES_PASSWORD` | the database password you generated |
| `TUNNEL_TOKEN` | from [Cloudflare setup](cloudflare.md) |
| `TURNSTILE_SITE_KEY` | from Turnstile |
| `TURNSTILE_SECRET_KEY` | from Turnstile |
| `ADMIN_BOOTSTRAP_EMAIL` | your admin email |
| `ADMIN_BOOTSTRAP_PASSWORD` | a strong first password |

Everything else has a safe default. The complete list is in [Environment variables](../configuration/environment.md).

!!! warning "Secrets stay in the environment"
    Never commit the real `.env`. Keep it in Komodo's secret store. The dashboard shows whether a secret is set, never the value.

## 3. Where the data lives

All persistent data sits in plain host folders under `SCB_DATA_DIR` (default `/root/simple_bot_data`):

| Folder | Used by | Holds |
|---|---|---|
| `postgres/` | `postgres` | the database |
| `redis/` | `redis` | cache, queue and rate-limit state (append-only file) |
| `media/` | `api-public`, `api-admin`, `worker` | logos, bubble icons, uploaded knowledge files, extracted images |

You do not need to create them. Docker creates missing folders on first start, Postgres and Redis fix the ownership of their own folder, and `api-admin` hands `media/` to the app user (uid `10001`) before it does anything else. Back up the whole folder together with `APP_MASTER_KEY`, see [Backup and restore](../operations/backup-restore.md).

!!! note "Coming from 0.1.0?"
    0.1.0 kept data in named Docker volumes. Move it into the folder before you deploy 0.1.1, see [Upgrading from 0.1.0 to 0.1.1](../operations/upgrades.md#upgrading-from-010-to-011-move-named-volumes-to-bind-mounts).

## 4. Deploy

Press **Deploy**. Komodo pulls the three images and brings the stack up in dependency order:

1. `postgres` and `redis` become healthy.
2. `api-admin` starts, upgrades the database to the latest schema, then begins serving and turns healthy. It is the only container that runs migrations.
3. `api-public`, `worker` and `dashboard` start once `api-admin` is healthy.
4. `cloudflared` starts after `api-public`.

If the stack stops at `api-admin`, open its logs. The usual causes are a wrong `POSTGRES_PASSWORD` against an existing database, a failed migration, or a missing variable (compose prints `set X`). A first start can take a minute or two; the health check allows three minutes before it counts failures.

## 5. Check health

```bash
docker compose -p <project> ps    # <project> is the Komodo stack name, e.g. chatbot
```

All seven services should be `running` (and `healthy` where a check exists). Nothing is left in an `exited` state, so Komodo shows the stack as healthy.

## 6. Reach the dashboard

Only the dashboard publishes a host port, by default on loopback:

```
http://127.0.0.1:8090
```

To reach it from another machine on your home network, set `DASHBOARD_BIND` to the host's LAN address, then read the note on [the dashboard over LAN http](../operations/troubleshooting.md#dashboard-over-lan-http).

## Plain docker compose

Without Komodo:

```bash
cd deploy
cp .env.example .env     # fill it in
docker compose up -d
docker compose logs -f api-admin    # "database is up to date", then the app starts
```

## What the stack contains

See [Components](../architecture/components.md) and [Network layout](../architecture/network.md).
