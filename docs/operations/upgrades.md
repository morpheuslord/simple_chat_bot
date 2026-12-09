# Upgrades

Upgrading means pointing the stack at a newer image tag. Nothing is built on the host.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant K as Komodo
    participant D as Docker
    participant G as GHCR
    participant M as migrate
    participant S as Services
    O->>O: Read the changelog
    O->>O: Back up Postgres and media
    O->>K: Set SCB_VERSION to the new version
    K->>D: Redeploy
    D->>G: Pull new images
    D->>M: Run migrate (Alembic upgrade head)
    M-->>D: exit 0
    D->>S: Restart api-public, api-admin, worker, dashboard
    O->>S: Run the verify checklist
```

## Steps

1. Read the [changelog](../changelog.md) for the target version.
2. [Back up](backup-restore.md) Postgres and the media volume.
3. Change `SCB_VERSION` in the stack environment, for example `0.1.0` to `0.2.0`.
4. Redeploy. Images are pulled, `migrate` runs first, then services restart.
5. Check `docker compose -p scb ps` and the dashboard. Run the [verify checklist](../getting-started/verify.md) if the release changed protection behaviour.

## Version tags

| Tag | Meaning | Use for |
|---|---|---|
| `0.1.0` | Exact release | Production. Fully reproducible. |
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

## Staying safe

- Do not run `edge` in production.
- Upgrade one minor version at a time if you skipped several.
- After upgrading, sign in to the dashboard and confirm bots and knowledge are intact.
- The Pydantic AI (2.80.0) and Docling (2.157.0) libraries are pinned to exact versions in each release, so behaviour changes only when you change `SCB_VERSION`.
