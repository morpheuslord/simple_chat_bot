# Upgrades

Upgrading means pointing the stack at a newer image tag. Nothing is built on the host.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant K as Komodo
    participant D as Docker
    participant G as GHCR
    participant M as api-admin
    participant S as Other services
    O->>O: Read the changelog
    O->>O: Back up Postgres and media
    O->>K: Set SCB_VERSION to the new version
    K->>D: Redeploy
    D->>G: Pull new images
    D->>M: Start api-admin (Alembic upgrade head, then serve)
    M-->>D: healthy
    D->>S: Restart api-public, worker, dashboard
    O->>S: Run the verify checklist
```

## Steps

1. Read the [changelog](../changelog.md) for the target version.
2. [Back up](backup-restore.md) Postgres and the media folder.
3. Change `SCB_VERSION` in the stack environment, for example `0.1.1` to `0.2.0`.
4. Redeploy. Images are pulled, `api-admin` migrates the database and turns healthy, then the other services restart.
5. Check `docker compose -p <project> ps` and the dashboard. Run the [verify checklist](../getting-started/verify.md) if the release changed protection behaviour.

## Version tags

| Tag | Meaning | Use for |
|---|---|---|
| `0.1.1` | Exact release | Production. Fully reproducible. |
| `0.1` | Latest patch of that minor | Production if you accept patch updates on redeploy |
| `latest` | Latest non-pre-release | Convenience. Not reproducible. |
| `edge` | Latest build of `main` | Testing only |

All three images (`api`, `worker`, `dashboard`) must run the **same** version. One variable sets all of them.

## Rolling back

Set `SCB_VERSION` back to the old version and redeploy. If the new version ran a schema migration, the old code may not understand the new schema. **Downgrading across a migration needs a database restore** from the backup taken in step 2. The changelog says when a release contains a migration.

```mermaid
flowchart TD
    P["Problem after upgrade"] --> Q{"Did a migration run?"}
    Q -->|no| R1["Set SCB_VERSION back<br/>redeploy"]
    Q -->|yes| R2["Set SCB_VERSION back<br/>restore the pre-upgrade backup"]
```

## Upgrading from 0.1.0 to 0.1.1: move named volumes to bind mounts

0.1.0 kept its data in three named Docker volumes. 0.1.1 uses host folders under `SCB_DATA_DIR` (default `/root/simple_bot_data`) and drops the one-shot `migrate` container. Deploying 0.1.1 without moving the data starts on **empty** folders: your bots and knowledge would seem gone (they are still in the old volumes). Move the data first.

Volume names are `<project>_pgdata`, `<project>_redisdata` and `<project>_media`, where `<project>` is the compose project name. For a Komodo stack named `chatbot` they are `chatbot_pgdata`, `chatbot_redisdata` and `chatbot_media`. Check with:

```bash
docker volume ls --filter name=chatbot_
```

Run every step on the Docker host, as root.

1. **Back up** Postgres while the old stack still runs:

    ```bash
    docker compose -p chatbot exec -T postgres pg_dump -U scb -Fc scb > scb-before-0.1.1.dump
    ```

2. **Stop the stack and remove its containers.** In Komodo press **Destroy** (it runs `docker compose down`, which keeps named volumes), or run `docker compose -p chatbot down`. Never add `-v`: that deletes the volumes. Removing the containers also clears the old `migrate` container.

3. **Create the folders:**

    ```bash
    mkdir -p /root/simple_bot_data/{postgres,redis,media}
    ```

4. **Copy each volume into its folder.** `cp -a` keeps owners and modes:

    ```bash
    docker run --rm -v chatbot_pgdata:/from -v /root/simple_bot_data/postgres:/to alpine cp -a /from/. /to/
    docker run --rm -v chatbot_redisdata:/from -v /root/simple_bot_data/redis:/to alpine cp -a /from/. /to/
    docker run --rm -v chatbot_media:/from -v /root/simple_bot_data/media:/to alpine cp -a /from/. /to/
    ```

    Generic form: `docker run --rm -v <project>_<volume>:/from -v <dir>:/to alpine cp -a /from/. /to/`. On an SELinux host (Fedora, RHEL) write `/to:z` instead of `/to`.

5. **Redeploy at 0.1.1.** Set `SCB_VERSION=0.1.1` in the stack environment. Add `SCB_DATA_DIR=/root/simple_bot_data` too if you want it explicit; it is the default. Press **Deploy**.

6. **Verify:**

    ```bash
    docker compose -p chatbot ps                 # 7 services running/healthy, no migrate, nothing exited
    docker compose -p chatbot logs api-admin | grep "database is up to date"
    docker inspect chatbot-postgres-1 --format '{{range .Mounts}}{{.Type}} {{.Source}}{{end}}'
                                                 # bind /root/simple_bot_data/postgres
    ls -ln /root/simple_bot_data/media           # owned by 10001 10001
    ```

    Then sign in to the dashboard and check that your bots, knowledge sources and logos are all there, and ask a test question through the widget. Komodo should now show the stack as healthy.

7. **Optional, once you are sure:** delete the old volumes. This cannot be undone, so keep the step 1 dump until you are confident.

    ```bash
    docker volume rm chatbot_pgdata chatbot_redisdata chatbot_media
    ```

If the new stack comes up empty, stop it, check that step 4 copied into the folders that `SCB_DATA_DIR` points at, and redeploy. The old volumes are untouched until step 7.

## Staying safe

- Do not run `edge` in production.
- Upgrade one minor version at a time if you skipped several.
- After upgrading, sign in to the dashboard and confirm bots and knowledge are intact.
- The Pydantic AI (2.80.0) and Docling (2.157.0) libraries are pinned to exact versions in each release, so behaviour changes only when you change `SCB_VERSION`.
