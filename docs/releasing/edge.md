# Edge images

Every push to `main` builds and pushes `:edge` images for all three components:

- `ghcr.io/morpheuslord/simple-chat-bot-api:edge`
- `ghcr.io/morpheuslord/simple-chat-bot-worker:edge`
- `ghcr.io/morpheuslord/simple-chat-bot-dashboard:edge`

```mermaid
flowchart LR
    M["Push to main"] --> B["Build amd64 and arm64"]
    B --> E[":edge"]
    R["Publish release"] --> V[":X.Y.Z, :X.Y, :latest"]
```

`edge` has no version check and no release assets. It is the latest state of `main`, rebuilt by every push to `main` (the same `release` workflow, without the release-only jobs).

## Use it for

- Trying a change on your homelab before you cut a release.
- Verifying that a fix works in the real stack.

Set `SCB_VERSION=edge` on a **test** stack. Never on production. `edge` moves, so two deploys of `edge` can differ, and it may include a schema migration you cannot cleanly roll back.

## Pulling a fresh edge

Komodo or Docker caches tags. To force an update, redeploy with pull always, or:

```bash
docker compose -p scb pull && docker compose -p scb up -d
```

## Cleaning up

GHCR keeps old untagged layers. Delete unused package versions in the GitHub package settings if storage matters.
