# Release pipeline

The `release` workflow turns a published GitHub Release into multi-arch images and deploy files.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant GH as GitHub
    participant VC as Job version-check
    participant IM as Job images matrix
    participant GR as GHCR
    participant RA as Job release-assets
    O->>GH: Publish release v0.1.0 (UI or gh release create)
    GH->>VC: release published event
    VC->>VC: Compare tag with every version in the code
    alt a version differs
        VC-->>GH: fail, nothing is pushed
    else all match
        VC->>IM: needs satisfied
        par api
            IM->>GR: build amd64 and arm64, push 0.1.0, 0.1, latest
        and worker
            IM->>GR: build amd64 and arm64, push 0.1.0, 0.1, latest
        and dashboard
            IM->>GR: build amd64 and arm64, push 0.1.0, 0.1, latest
        end
        IM->>RA: images done
        RA->>GH: upload compose.yaml and env.example pinned to 0.1.0
    end
```

## Triggers

| Event | Result |
|---|---|
| Push to `main` | `:edge` images (no version check, no assets) |
| Release **published** | `:X.Y.Z`, `:X.Y` and `:latest` images, plus deploy files on the release |
| Manual run (`workflow_dispatch`) | Builds and pushes per the ref it runs on |

`:latest` is skipped for pre-releases.

## Job 1: version-check

Runs only for release events. It reads the release tag (it must look like `vX.Y.Z`) and compares it with every version declared in the code:

- `pyproject.toml`, `core/pyproject.toml`, `api/pyproject.toml`, `worker/pyproject.toml`
- `widget/package.json` and `dashboard/package.json` (when present)

Any mismatch stops the release before an image is pushed. See [Versioning](../releasing/versioning.md).

## Job 2: images

A matrix of three images, built with QEMU and Buildx for `linux/amd64` and `linux/arm64`, pushed to GHCR with a GitHub Actions layer cache scoped per image.

| Matrix entry | Image | Dockerfile |
|---|---|---|
| `api` | `ghcr.io/morpheuslord/simple-chat-bot-api` | `api/Dockerfile` |
| `worker` | `ghcr.io/morpheuslord/simple-chat-bot-worker` | `worker/Dockerfile` |
| `dashboard` | `ghcr.io/morpheuslord/simple-chat-bot-dashboard` | `dashboard/Dockerfile` |

`fail-fast` is off, so one failing image does not cancel the others.

## Job 3: release-assets

After the images exist, the job attaches to the GitHub Release:

- `compose.yaml`: the production compose file with `SCB_VERSION` defaulting to the release version
- `env.example`: the environment template with `SCB_VERSION` set to the release version

So a Komodo stack created from the release files pulls matching images by default.

## Tag pattern

```mermaid
flowchart LR
    T["Release v1.2.3"] --> A["ghcr.io/.../simple-chat-bot-api:1.2.3"]
    T --> B["...:1.2"]
    T --> C["...:latest"]
    M["Push to main"] --> E["...:edge"]
```

## Permissions

The workflow runs with `packages: write` and `contents: write`, using the built-in `GITHUB_TOKEN`. There are no stored registry credentials.
