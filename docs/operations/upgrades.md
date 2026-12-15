# Upgrades

Upgrading means pointing the stack at a newer image tag. Nothing is built on the host.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant D as Docker Compose
    participant G as GHCR
    participant M as api-admin
    participant S as Other services
    O->>O: Read the changelog
    O->>O: Back up SCB_DATA_DIR and .env
    O->>O: Set SCB_VERSION in .env
    O->>D: docker compose pull, then up -d
    D->>G: Pull new images
    D->>M: Start api-admin (Alembic upgrade head, then serve)
    M-->>D: healthy
    D->>S: Restart api-public, worker, dashboard, console-tunnel
    O->>S: Run the verify checklist
```

## Steps

1. Read the [changelog](../changelog.md) for the target version.
2. [Back up](backup-restore.md) Postgres and the media folder, or the whole data folder.
3. Change `SCB_VERSION` in `.env`, for example `1.0.0` to `1.0.1`. If the release's `compose.yaml` or `env.example` changed, take the new `compose.yaml` and add any new variables to your `.env`.
4. Run `docker compose pull`, then `docker compose up -d`. `api-admin` migrates the database and turns healthy, then the other services restart.
5. Check `docker compose ps` and the dashboard. Run the [verify checklist](../getting-started/verify.md) if the release changed protection behaviour.

## Version tags

| Tag | Meaning | Use for |
|---|---|---|
| `1.0.0` | Exact release | Production. Fully reproducible. |
| `1.0` | Newest patch of that minor | Only if you accept patch updates on every pull |
| `edge` | Newest build of `main` | Testing only |

Set an exact version. The registry also carries a floating tag for the newest release, but a stack that follows it can change on any pull, and a rollback has no version to go back to.

All three images (`api`, `worker`, `dashboard`) must run the **same** version. One variable sets all of them.

## Rolling back

Set `SCB_VERSION` back to the old version and run `docker compose up -d`. If the new version ran a schema migration, the old code may not understand the new schema. **Downgrading across a migration needs a database restore** from the backup taken in step 2. The changelog says when a release contains a migration.

```mermaid
flowchart TD
    P["Problem after upgrade"] --> Q{"Did a migration run?"}
    Q -->|no| R1["Set SCB_VERSION back<br/>docker compose up -d"]
    Q -->|yes| R2["Set SCB_VERSION back<br/>restore the pre-upgrade backup"]
```

## Upgrading from 0.1.x to 1.0.0

1.0.0 changes the deploy files, not just the images, so take the new
`compose.yaml` and `env.example` from the release.

1. **Back up** the data folder and your current environment values.
2. **Keep your data folder.** `SCB_DATA_DIR` no longer has a default, so the
   compose file stops with `set SCB_DATA_DIR in .env` until you set it. Set it
   to the folder that holds your existing `postgres/`, `redis/` and `media/`
   folders. If you never set it in 0.1.x, the old compose file's built-in
   default was used; before you stop the old stack, this prints the folder
   behind Postgres (drop the trailing `/postgres`):
   `docker inspect scb-postgres-1 --format '{{range .Mounts}}{{.Source}}{{end}}'`.
   Pointing it at a new, empty folder starts a fresh install.
3. **Carry over your values.** Copy your old `CHAT_DOMAIN`, `APP_MASTER_KEY`,
   `POSTGRES_PASSWORD`, `TUNNEL_TOKEN` and Turnstile keys into the new `.env`.
   The master key and database password must stay the same.
4. **Check the service names.** The chat tunnel service is `cloudflared`, and
   there is a new `console-tunnel` service for the optional
   [remote console](../getting-started/remote-console.md). It is a separate
   tunnel with its own hostname; put its domain and token in
   `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN` in `.env`, or leave them empty
   and enter them in the dashboard. Run
   `docker compose up -d --remove-orphans` so containers from services the new
   file no longer has are removed.
5. **Sign in again.** Sessions now end after 30 minutes without a request and
   12 hours after sign-in. Make [recovery codes](../dashboard/security.md#recovery-codes)
   once you are in.

## Upgrading from 0.1.0 to 0.1.1: move named volumes to bind mounts

0.1.0 kept its data in three named Docker volumes. 0.1.1 moved to host folders under `SCB_DATA_DIR` and dropped the one-shot `migrate` container. Deploying 0.1.1 or later without moving the data starts on **empty** folders: your bots and knowledge would seem gone (they are still in the old volumes). Move the data first. If you are going straight to 1.0.0, do this first and then follow the section above.

Volume names are `<project>_pgdata`, `<project>_redisdata` and `<project>_media`, where `<project>` is the compose project name (`scb` for plain `docker compose`, or your stack name in a compose manager). The commands below use `scb` and a data folder in `DATA`. Check with:

```bash
docker volume ls --filter name=scb_
DATA=/srv/simple-chat-bot/data     # the folder you will set as SCB_DATA_DIR
```

Run every step on the Docker host, as root.

1. **Back up** Postgres while the old stack still runs:

    ```bash
    docker compose -p scb exec -T postgres pg_dump -U scb -Fc scb > scb-before-0.1.1.dump
    ```

2. **Stop the stack and remove its containers** with `docker compose -p scb down`. It keeps named volumes. Never add `-v`: that deletes the volumes. Removing the containers also clears the old `migrate` container.

3. **Create the folders:**

    ```bash
    mkdir -p "$DATA"/{postgres,redis,media}
    ```

4. **Copy each volume into its folder.** `cp -a` keeps owners and modes:

    ```bash
    docker run --rm -v scb_pgdata:/from -v "$DATA/postgres":/to alpine cp -a /from/. /to/
    docker run --rm -v scb_redisdata:/from -v "$DATA/redis":/to alpine cp -a /from/. /to/
    docker run --rm -v scb_media:/from -v "$DATA/media":/to alpine cp -a /from/. /to/
    ```

    Generic form: `docker run --rm -v <project>_<volume>:/from -v <dir>:/to alpine cp -a /from/. /to/`. On an SELinux host (Fedora, RHEL) write `/to:z` instead of `/to`.

5. **Start the new version.** Set `SCB_DATA_DIR` to the same folder as `DATA` and `SCB_VERSION` to the new version in `.env`, then run `docker compose up -d`.

6. **Verify:**

    ```bash
    docker compose -p scb ps                     # every service running, nothing exited
    docker compose -p scb logs api-admin | grep "database is up to date"
    docker inspect scb-postgres-1 --format '{{range .Mounts}}{{.Type}} {{.Source}}{{end}}'
                                                 # bind <your DATA>/postgres
    ls -ln "$DATA/media"                         # owned by 10001 10001
    ```

    Then sign in to the dashboard and check that your bots, knowledge sources and logos are all there, and ask a test question through the widget.

7. **Optional, once you are sure:** delete the old volumes. This cannot be undone, so keep the step 1 dump until you are confident.

    ```bash
    docker volume rm scb_pgdata scb_redisdata scb_media
    ```

If the new stack comes up empty, stop it, check that step 4 copied into the folders that `SCB_DATA_DIR` points at, and start it again. The old volumes are untouched until step 7.

## Staying safe

- Do not run `edge` in production.
- Upgrade one minor version at a time if you skipped several.
- After upgrading, sign in to the dashboard and confirm bots and knowledge are intact.
- The Pydantic AI (2.80.0) and Docling (2.157.0) libraries are pinned to exact versions in each release, so behaviour changes only when you change `SCB_VERSION`.
