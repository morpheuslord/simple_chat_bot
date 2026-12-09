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
| `SCB_VERSION` | `0.1.0` |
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

## 3. Deploy

Press **Deploy**. Komodo pulls the three images and brings the stack up in dependency order:

1. `postgres` and `redis` become healthy.
2. `migrate` runs once, then exits with code 0.
3. `api-public`, `api-admin` and `worker` start.
4. `dashboard` and `cloudflared` start.

If the stack stops at `migrate`, open its logs. The usual causes are a wrong `POSTGRES_PASSWORD` in an existing volume, or a missing variable (compose prints `set X`).

## 4. Check health

```bash
docker compose -p scb ps
```

Every service should be `running` (and `healthy` where a check exists). `migrate` shows `exited (0)`.

## 5. Reach the dashboard

Only the dashboard publishes a host port, by default on loopback:

```
http://127.0.0.1:8090
```

To reach it from another machine on your home network, set `DASHBOARD_BIND` to the host's LAN address, then read the note on [login over LAN http](../operations/troubleshooting.md#dashboard-login-fails-over-lan-http).

## Plain docker compose

Without Komodo:

```bash
cd deploy
cp .env.example .env     # fill it in
docker compose up -d
docker compose logs -f migrate
```

## What the stack contains

See [Components](../architecture/components.md) and [Network layout](../architecture/network.md).
