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
    participant MG as migrate
    participant S as Other services
    O->>K: Deploy stack (compose.yaml + env)
    K->>D: docker compose up
    D->>G: Pull images at SCB_VERSION
    D->>PG: Start postgres
    PG-->>D: healthy (pg_isready)
    D->>MG: Start migrate
    MG->>PG: Alembic upgrade head
    MG-->>D: exit 0
    D->>S: Start api-public, api-admin, worker (needs redis healthy)
    D->>S: Start dashboard, then cloudflared
    S-->>O: Stack running
```

## Start-up order

```mermaid
flowchart TD
    PG["postgres<br/>healthy"] --> MG["migrate<br/>completed successfully"]
    RD["redis<br/>healthy"] --> PUB["api-public"]
    RD --> ADM["api-admin"]
    RD --> WRK["worker"]
    MG --> PUB
    MG --> ADM
    MG --> WRK
    ADM --> DSH["dashboard"]
    PUB --> CFD["cloudflared"]
```

If `migrate` fails, nothing downstream starts. Read its logs first.

## Upgrades

```mermaid
flowchart LR
    A["Set SCB_VERSION = new version"] --> B["Redeploy in Komodo"]
    B --> C["Images pulled"]
    C --> D["migrate runs first"]
    D --> E["Services restart"]
```

See [Upgrades](../operations/upgrades.md) for rollback and the migration caveat.

## What Komodo needs

| Item | Value |
|---|---|
| Compose file | `deploy/compose.yaml` from the repo, or `compose.yaml` attached to a release |
| Environment | the variables from `deploy/.env.example` (or `env.example` on the release) |
| Registry | public GHCR images need no credentials |

A step-by-step walkthrough is on [Komodo stack](../getting-started/komodo.md).
