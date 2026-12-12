# Compose deploy

`docker compose up -d` pulls images and starts the stack. Nothing is built on
the host. A compose manager such as Portainer or Dockge runs the same command
for you. The walkthrough is [Deploy with Docker Compose](../getting-started/docker-compose.md).

## Prerequisites

| Item | Value |
|---|---|
| Host | Linux with Docker Engine and Compose v2 |
| Compose file | `compose.yaml` attached to a release, or `deploy/compose.yaml` from the repo |
| Environment | `.env` next to `compose.yaml`, copied from `env.example` (or `deploy/.env.example`) |
| Data folder | `SCB_DATA_DIR` in `.env`, for example `./data` |
| Registry | public GHCR images need no credentials |

## From `up -d` to a running stack

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant D as Docker on your host
    participant G as GHCR
    participant PG as postgres and redis
    participant AD as api-admin
    participant S as Other services
    O->>D: docker compose up -d (compose.yaml + .env)
    D->>D: Read .env, stop with "set X" if a required value is empty
    D->>G: Pull images at SCB_VERSION
    D->>D: Create missing folders under SCB_DATA_DIR
    D->>PG: Start postgres and redis
    PG-->>D: healthy (pg_isready, redis-cli ping)
    D->>AD: Start api-admin (as root)
    AD->>AD: chown media/ to 10001, switch to the app user
    AD->>PG: Alembic upgrade head
    AD->>AD: Serve on 8081
    AD-->>D: healthy (/healthz)
    D->>S: Start api-public, worker, dashboard, console-tunnel
    D->>S: Start cloudflared after api-public
    S-->>O: Stack running, nothing exited
```

## Start-up order

```mermaid
flowchart TD
    PG["postgres<br/>healthy"] --> ADM["api-admin<br/>migrates, then serves<br/>healthy"]
    RD["redis<br/>healthy"] --> ADM
    RD --> PUB["api-public"]
    RD --> WRK["worker"]
    ADM --> PUB
    ADM --> WRK
    ADM --> DSH["dashboard"]
    ADM --> CON["console-tunnel<br/>idle until remote access is on"]
    PUB --> CHT["cloudflared<br/>chat tunnel"]
```

If the migration fails, `api-admin` exits and restarts, never turns healthy,
and nothing downstream starts. Read its logs first:
`docker compose logs api-admin`.

## First admin sign-in

```mermaid
flowchart LR
    A[".env has ADMIN_BOOTSTRAP_EMAIL<br/>and ADMIN_BOOTSTRAP_PASSWORD"] --> B["api-admin creates<br/>the owner on first start"]
    B --> C["Open http://127.0.0.1:8090"]
    C --> D["Sign in, set up two-factor"]
    D --> E["Remove the password from .env<br/>docker compose up -d"]
```

See [First admin](../getting-started/first-admin.md).

## Data on the host

```mermaid
flowchart LR
    DIR[("SCB_DATA_DIR<br/>set in .env")] --> P["postgres/"] --> PGC["postgres<br/>/var/lib/postgresql/data"]
    DIR --> R["redis/"] --> RDC["redis<br/>/data"]
    DIR --> M["media/"] --> MC["api-public, api-admin, worker<br/>/data/media"]
```

A relative `SCB_DATA_DIR` is relative to the folder that holds `compose.yaml`.
Docker creates missing folders as root. Postgres and Redis set the ownership of
their own folder on start. `api-admin` starts as root, hands `media/` to uid
`10001`, then switches to that user before it migrates or serves.

## Upgrades

```mermaid
flowchart LR
    B0["Back up SCB_DATA_DIR"] --> A["Set SCB_VERSION = new version"]
    A --> B["docker compose pull"]
    B --> C["docker compose up -d"]
    C --> D["api-admin migrates, then serves"]
    D --> E["Other services start once it is healthy"]
```

See [Upgrades](../operations/upgrades.md) for rollback and the migration
caveat.

## Backups

```mermaid
flowchart LR
    S["docker compose stop"] --> T["Archive SCB_DATA_DIR"]
    T --> U["docker compose start"]
    K[".env with APP_MASTER_KEY"] --> V["Store apart from the archive"]
```

See [Backup and restore](../operations/backup-restore.md).
