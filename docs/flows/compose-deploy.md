# Compose deploy

`docker compose up -d` pulls images and starts the stack. Nothing is built on
the host. A compose manager such as Komodo or Portainer runs the same command
for you.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant D as Docker on your host
    participant G as GHCR
    participant PG as postgres
    participant AD as api-admin
    participant S as Other services
    O->>D: docker compose up -d (compose.yaml + .env)
    D->>G: Pull images at SCB_VERSION
    D->>D: Create missing folders under SCB_DATA_DIR
    D->>PG: Start postgres and redis
    PG-->>D: healthy (pg_isready, redis-cli ping)
    D->>AD: Start api-admin (as root)
    AD->>AD: chown media/ to 10001, drop root
    AD->>PG: Alembic upgrade head
    AD->>AD: Serve on 8081
    AD-->>D: healthy (/healthz)
    D->>S: Start api-public, worker, dashboard, console-tunnel
    D->>S: Start chat-tunnel after api-public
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
    PUB --> CHT["chat-tunnel"]
```

If the migration fails, `api-admin` exits and restarts, never turns healthy,
and nothing downstream starts. Read its logs first:
`docker compose logs api-admin`.

## Data on the host

```mermaid
flowchart LR
    DIR[("SCB_DATA_DIR<br/>default ./data")] --> P["postgres/"] --> PGC["postgres<br/>/var/lib/postgresql/data"]
    DIR --> R["redis/"] --> RDC["redis<br/>/data"]
    DIR --> M["media/"] --> MC["api-public, api-admin, worker<br/>/data/media"]
```

A relative `SCB_DATA_DIR` is relative to the folder that holds `compose.yaml`.
Docker creates missing folders as root. Postgres and Redis chown their own
folder on start. `api-admin` starts as root with only the `CHOWN`, `SETUID` and
`SETGID` capabilities, hands `media/` to uid `10001`, then switches to that user
for good before migrating or serving.

## Upgrades

```mermaid
flowchart LR
    A["Set SCB_VERSION = new version"] --> B["docker compose pull"]
    B --> C["docker compose up -d"]
    C --> D["api-admin migrates, then serves"]
    D --> E["Other services restart once it is healthy"]
```

See [Upgrades](../operations/upgrades.md) for rollback and the migration caveat.

## What the deploy needs

| Item | Value |
|---|---|
| Compose file | `compose.yaml` attached to a release, or `deploy/compose.yaml` from the repo |
| Environment | the variables from `env.example` (or `deploy/.env.example`) in `.env` |
| Registry | public GHCR images need no credentials |

A step-by-step walkthrough is on [Deploy with Docker Compose](../getting-started/docker-compose.md).
