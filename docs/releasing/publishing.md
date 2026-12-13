# Publishing a release

Nothing is released by pushing a tag alone. A release exists when you **publish a GitHub Release**. The workflow listens for the `release: published` event.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner
    participant GH as GitHub
    participant WF as release workflow
    participant GR as GHCR
    O->>GH: Create and publish release v0.1.0
    GH->>WF: event release published
    WF->>WF: version-check
    WF->>GR: images 0.1.0, 0.1, latest
    WF->>GH: attach compose.yaml and env.example
    O->>O: Set SCB_VERSION=0.1.0 in .env, docker compose up -d
```

## Before you publish

- [ ] All versions equal the new version ([Versioning](versioning.md))
- [ ] `CHANGELOG.md` has the release section with the date
- [ ] CI is green on `main`
- [ ] You tried the `:edge` images ([Edge images](edge.md))
- [ ] The docs are updated

## Option 1: GitHub web UI

1. Repository, **Releases**, **Draft a new release**.
2. **Choose a tag**: type `v0.1.0` and choose **Create new tag on publish**, target `main`.
3. Title `v0.1.0`. Paste the changelog section into the notes.
4. Tick **Set as a pre-release** only for release candidates.
5. **Publish release**.

## Option 2: GitHub CLI

```bash
gh release create v0.1.0 \
  --target main \
  --title "v0.1.0" \
  --notes-file <(sed -n '/^## \[0.1.0\]/,/^## \[/p' CHANGELOG.md | sed '$d')
```

For a pre-release add `--prerelease`.

## What the workflow does

1. **version-check** compares the tag with every version file.
2. **images** builds `api`, `worker` and `dashboard` for `linux/amd64` and `linux/arm64` and pushes `0.1.0`, `0.1` and `latest` to GHCR.
3. **release-assets** uploads `compose.yaml` and `env.example` to the release, with `SCB_VERSION` defaulting to `0.1.0`. It only runs after all three images were pushed.

Watch it under **Actions**, workflow `release`. Multi-arch builds take a while, mostly the worker image (it bakes in the models).

See [Release pipeline](../flows/release-pipeline.md) for the diagram.

## After it finishes

1. Check the three packages on GHCR show tag `0.1.0` with both architectures.
2. On your stack, set `SCB_VERSION=0.1.0` in `.env`, then run `docker compose pull` and `docker compose up -d`. See [Upgrades](../operations/upgrades.md).
3. Run the [verify checklist](../getting-started/verify.md).

## If it fails

| Failure | Fix |
|---|---|
| `version-check` mismatch | Fix the versions, merge, delete the release and tag, publish again |
| Image build fails | Fix, then delete the release and tag and publish again. Nothing was pushed under the version tag unless that image's build had already succeeded. |
| Rerun | Use **Re-run failed jobs** in Actions for transient errors |

To delete a release and its tag so the version can be published again:

```bash
gh release delete v0.1.0 --cleanup-tag --yes
```

Be careful: if an image for that version was already pushed, re-publishing overwrites the tag. Do not reuse a version that anyone has deployed.
