# Komodo deploy

Komodo pulls images and runs the compose stack. Nothing is built on the homelab.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant K as Komodo
    participant D as Docker on homelab
    participant G as GHCR
    participant PG as postgres
    participant AD as api-admin
    participant S as Other services
    O->>K: Deploy stack (compose.yaml + env)
    K->>D: docker compose up
    D->>G: Pull images at SCB_VERSION
    D->>D: Create missing folders under SCB_DATA_DIR
    D->>PG: Start postgres and redis
    PG-->>D: healthy (pg_isready, redis-cli ping)
    D->>AD: Start api-admin (as root)
    AD->>AD: chown media/ to 10001, drop root
    AD->>PG: Alembic upgrade head
    AD->>AD: Serve on 8081
    AD-->>D: healthy (/healthz)
    D->>S: Start api-public, worker, dashboard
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
    PUB --> CFD["cloudflared"]
```

If the migration fails, `api-admin` exits and restarts, never turns healthy, and nothing downstream starts. Read its logs first: `docker compose -p <project> logs api-admin`.

## Data on the host

```mermaid
flowchart LR
    DIR[("SCB_DATA_DIR<br/>/root/simple_bot_data")] --> P["postgres/"] --> PGC["postgres<br/>/var/lib/postgresql/data"]
    DIR --> R["redis/"] --> RDC["redis<br/>/data"]
    DIR --> M["media/"] --> MC["api-public, api-admin, worker<br/>/data/media"]
```

Docker creates missing folders as root. Postgres and Redis chown their own folder on start. `api-admin` starts as root with only the `CHOWN`, `SETUID` and `SETGID` capabilities, hands `media/` to uid `10001`, then switches to that user for good before migrating or serving.

## Upgrades

```mermaid
flowchart LR
    A["Set SCB_VERSION = new version"] --> B["Redeploy in Komodo"]
    B --> C["Images pulled"]
    C --> D["api-admin migrates, then serves"]
    D --> E["Other services restart once it is healthy"]
```

See [Upgrades](../operations/upgrades.md) for rollback and the migration caveat.

## What Komodo needs

| Item | Value |
|---|---|
| Compose file | `deploy/compose.yaml` from the repo, or `compose.yaml` attached to a release |
| Environment | the variables from `deploy/.env.example` (or `env.example` on the release) |
| Registry | public GHCR images need no credentials |

A step-by-step walkthrough is on [Komodo stack](../getting-started/komodo.md).
