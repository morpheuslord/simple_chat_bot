# Deploy with Docker Compose

The stack is one compose file, `compose.yaml`, that pulls prebuilt images from
GitHub Container Registry. Nothing is built on your host. It is the simple
default stack: every service shares the default compose network, all data
lives in one host folder, and Cloudflare tunnels carry the traffic from
outside.

## 1. Check the prerequisites

You need:

- a Linux host with Docker Engine and the Compose v2 plugin
  (`docker compose version` prints a version);
- the chat tunnel token and Turnstile keys from
  [Cloudflare setup](cloudflare.md);
- about 15 GB of free disk for the images, plus room for your data.

The full list, with sizing, is on [Prerequisites](prerequisites.md).

## 2. Get the files and fill in `.env`

Download `compose.yaml` and `env.example` from the GitHub Release you want to
run, into a new folder:

```bash
mkdir -p ~/simple-chat-bot && cd ~/simple-chat-bot
# download compose.yaml and env.example from the release page, then:
cp env.example .env
```

The same files are in `deploy/` of a repository checkout (`compose.yaml` and
`.env.example`). Run every command on this page from the folder that holds
`compose.yaml`.

Open `.env` and fill in at least these:

| Variable | Value |
|---|---|
| `SCB_VERSION` | the exact release to run, such as `1.0.0` |
| `SCB_DATA_DIR` | the host folder for all data, see the next step |
| `CHAT_DOMAIN` | your chat hostname, such as `chat.example.com` |
| `APP_MASTER_KEY` | base64 of 32 random bytes (command below) |
| `POSTGRES_PASSWORD` | a long random password |
| `TUNNEL_TOKEN` | the chat tunnel token |
| `TURNSTILE_SITE_KEY` | from Turnstile |
| `TURNSTILE_SECRET_KEY` | from Turnstile |
| `ADMIN_BOOTSTRAP_EMAIL` | your admin email |
| `ADMIN_BOOTSTRAP_PASSWORD` | a strong first password, at least 12 characters |

```bash
python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"   # APP_MASTER_KEY
python3 -c "import secrets;print(secrets.token_urlsafe(32))"                                    # POSTGRES_PASSWORD
```

Pin `SCB_VERSION` to an exact version, so an upgrade happens only when you
change it. The other variables have working defaults. The complete list is in
[Environment variables](../configuration/environment.md).

If a required variable is empty, `docker compose` stops and prints
`set <NAME>`.

!!! warning "Keep secrets out of Git"
    Never commit the real `.env`. Store `APP_MASTER_KEY` somewhere safe and
    separate from your backups: without it, stored provider keys, tunnel tokens
    and two-factor secrets can't be read. The dashboard shows only whether a
    secret is set, never its value.

## 3. Choose where the data lives

All persistent data sits in plain host folders under `SCB_DATA_DIR`. The
compose file has no default for it, so set it in `.env`. The example file uses
`./data`, a folder next to `compose.yaml`. Any absolute path works too, for
example a folder on a larger disk.

```dotenv
SCB_DATA_DIR=./data
```

| Folder | Used by | Holds |
|---|---|---|
| `postgres/` | `postgres` | the database |
| `redis/` | `redis` | cache, queue and rate-limit state (append-only file) |
| `media/` | `api-public`, `api-admin`, `worker` | logos, bubble icons, uploaded knowledge files, extracted images |

You don't need to create them. Docker creates missing folders on first start,
Postgres and Redis fix the ownership of their own folder, and `api-admin` hands
`media/` to the app user (uid `10001`) before it does anything else.

!!! note "Upgrading from 0.x"
    Set `SCB_DATA_DIR` to the folder that holds your existing data before you
    start 1.0.0, or the stack starts on empty folders. See
    [Upgrades](../operations/upgrades.md).

## 4. Start the stack

```bash
docker compose pull
docker compose up -d
docker compose logs -f api-admin    # "database is up to date", then the app starts
```

The services come up in order:

1. `postgres` and `redis` start and turn healthy.
2. `api-admin` starts, upgrades the database to the current schema, then
   serves and turns healthy. It is the only container that runs migrations.
3. `api-public`, `worker`, `dashboard` and `console-tunnel` start once
   `api-admin` is healthy.
4. `cloudflared`, the chat tunnel, starts after `api-public`.

A first start can take a minute or two. The health check gives `api-admin`
three minutes before it counts failures. If the stack stops at `api-admin`,
read its logs. The usual causes are a wrong `POSTGRES_PASSWORD` for an existing
database, a failed migration, or a missing variable.

The [compose deploy flow](../flows/compose-deploy.md) draws the same order.

## 5. Check that it runs

```bash
docker compose ps
```

All eight services should be `running`, and every one except `cloudflared`
and `console-tunnel` should also show `healthy`. Those two have no health
check, so running is enough. Nothing should be `exited` or restarting. With
remote access off, which is the default, `console-tunnel` runs but opens no
connection.

For a fuller check, run the smoke test from a checkout of the repository:

```bash
CHAT_URL=https://chat.example.com ENV_FILE=deploy/.env ./deploy/smoke/smoke.sh
```

## 6. Sign in as the first admin

The dashboard is published on the host at `DASHBOARD_BIND:DASHBOARD_PORT`,
which is `127.0.0.1:8090` unless you change it. On the host, open:

```
http://127.0.0.1:8090
```

Sign in with `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD`, then set up
two-factor sign-in. [First admin](first-admin.md) walks through it, including
removing the bootstrap password afterwards.

To reach the dashboard from another machine:

- on your own network, set `DASHBOARD_BIND` to the host's LAN address and read
  [the dashboard over LAN http](../operations/troubleshooting.md#dashboard-over-lan-http);
- from anywhere, keep the port private and turn on the
  [remote console](remote-console.md), which runs through its own Cloudflare
  tunnel, optionally behind Cloudflare Access.

The public API is also published on the host, on `PUBLIC_API_PORT` (default
`8080`), for testing on the host itself. Visitors reach it through the chat
tunnel, so don't open that port to the internet. Requests that reach it from
your private network are trusted to say which visitor address they come from
(see `PUBLIC_TRUSTED_PROXIES` in
[Environment variables](../configuration/environment.md)), so firewall the port
if other people share that network.

## Upgrade

1. Read the release notes and back up the data folder (next section).
2. Set `SCB_VERSION` in `.env` to the new version. If the release's
   `compose.yaml` changed, download the new one too.
3. Pull and restart:

    ```bash
    docker compose pull
    docker compose up -d
    ```

`api-admin` migrates the database before it serves, and the other services
start again once it is healthy. [Upgrades](../operations/upgrades.md) covers
rollback.

## Back up

Everything worth keeping is the `SCB_DATA_DIR` folder plus your `.env`, which
holds `APP_MASTER_KEY`. For a consistent copy, stop the stack, archive the
folder and start the stack again. With `SCB_DATA_DIR=./data`:

```bash
docker compose stop
sudo tar czf scb-data-$(date +%F).tgz data
docker compose start
```

With an absolute path, archive that folder instead.
[Backup and restore](../operations/backup-restore.md) also shows a database
dump that needs no downtime, and how to restore.

## Using a compose manager

Any tool that runs compose files, such as Portainer or Dockge, works the same
way: give it `compose.yaml` and paste the contents of your `.env` into its
environment settings. A relative `SCB_DATA_DIR` is then relative to the folder
where the tool keeps the compose file, so an absolute path is easier to find.
Where these docs write `docker compose -p <project>`, use the project or stack
name the tool shows. Plain `docker compose` in the folder uses `scb`.

## What the stack contains

See [Components](../architecture/components.md) and
[Network layout](../architecture/network.md).
