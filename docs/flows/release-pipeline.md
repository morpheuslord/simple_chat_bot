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
| Manual run (`workflow_dispatch`) | Builds and pushes images. Tags follow the ref: `:edge` only on `main` (no version tags, because the version check and the release tags need a release event) |

`:latest` is skipped for pre-releases.

## Job 1: version-check

Runs only for release events. It reads the release tag (it must look like `vX.Y.Z`) and compares it with every version declared in the code:

- `pyproject.toml`, `core/pyproject.toml`, `api/pyproject.toml`, `worker/pyproject.toml`
- `widget/package.json` and `dashboard/package.json` (when present)

Any mismatch stops the release before an image is pushed. See [Versioning](../releasing/versioning.md).

## Job 2: images

Three images times two architectures. Each architecture builds natively on its own GitHub runner (`ubuntu-24.04` for `linux/amd64`, `ubuntu-24.04-arm` for `linux/arm64`), with no emulation, and pushes an untagged image by digest, recording which platform it built. A `manifests` job first scans each digest with Trivy for its own platform (`--platform linux/arm64` for the arm64 digest; without it Trivy on the amd64 runner looks for an amd64 child and fails). Any fixable HIGH or CRITICAL finding fails the job, after every digest has been scanned, so nothing gets a tag. Then it joins the two digests of each image into one multi-arch image and applies the tags. The runtime stages upgrade their OS packages at build time (`apt-get upgrade` in api and worker, `apk upgrade` in dashboard), so fixes released after the pinned base image are picked up. Builds start as soon as `version-check` succeeds or is skipped (every non-release run skips it). They do not wait for tests: the separate CI workflow runs those on every push and pull request, so check it is green before you publish a release. Each build has a 90-minute limit, and a newer push to `main` cancels an `edge` build still in progress; published releases always run to the end.

| Matrix entry | Image | Dockerfile |
|---|---|---|
| `api` | `ghcr.io/morpheuslord/simple-chat-bot-api` | `api/Dockerfile` |
| `worker` | `ghcr.io/morpheuslord/simple-chat-bot-worker` | `worker/Dockerfile` |
| `dashboard` | `ghcr.io/morpheuslord/simple-chat-bot-dashboard` | `dashboard/Dockerfile` |

`fail-fast` is off, so one failing image does not cancel the others. `release-assets` needs all three images, so a failed image means no assets are attached.

## Job 3: release-assets

After the images exist, the job (release events only) attaches to the GitHub Release, using `gh release upload --clobber`:

- `compose.yaml`: `deploy/compose.yaml` with every `${SCB_VERSION:-latest}` rewritten to `${SCB_VERSION:-<release version>}`
- `env.example`: `deploy/.env.example` with the `SCB_VERSION=` line set to the release version

So a stack started from the release files pulls that release's images, even if `.env` leaves `SCB_VERSION` empty.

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
