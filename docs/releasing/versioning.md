# Versioning

The project uses [Semantic Versioning](https://semver.org/) and keeps a [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) file. The first release is **0.1.0**.

## Where the version lives

Every one of these must equal the release tag (without the leading `v`):

| File | Field |
|---|---|
| `pyproject.toml` (root) | `project.version` |
| `core/pyproject.toml` | `project.version` |
| `api/pyproject.toml` | `project.version` |
| `worker/pyproject.toml` | `project.version` |
| `widget/package.json` | `version` |
| `dashboard/package.json` | `version` |

```mermaid
flowchart LR
    T["Release tag v0.1.0"] --> C{"Every version file equals 0.1.0?"}
    C -->|yes| GO["Images are built and pushed"]
    C -->|no| STOP["version-check fails<br/>nothing is pushed"]
```

The release workflow's `version-check` job refuses a release whose tag does not match **all** of them (the tag must look like `vX.Y.Z`), so an image can never carry a different version than its tag. The two `package.json` files are only compared when they exist.

## Bumping

1. Choose the new version (see below).
2. Edit every file in the table above.
3. In `CHANGELOG.md`, rename `[Unreleased]` or the pending heading to the version and date, and start a new unreleased section.
4. Commit: `chore: release 0.2.0`.
5. Merge to `main`, then [publish the release](publishing.md).

```bash
grep -n '^version' pyproject.toml core/pyproject.toml api/pyproject.toml worker/pyproject.toml
grep -n '"version"' widget/package.json dashboard/package.json
```

## Choosing the number

| Change | Bump |
|---|---|
| Breaking change to the public protocol, bot config shape, or required environment | Major (or minor while below 1.0) |
| New feature, new setting, new endpoint | Minor |
| Bug fix, docs, dependency bump with no behaviour change | Patch |

While the project is below 1.0, minor versions may contain breaking changes. The changelog says so.

## Image tags from a release `v1.2.3`

| Tag | Produced |
|---|---|
| `1.2.3` | always |
| `1.2` | always |
| `latest` | unless the release is marked as a pre-release |

Pre-releases (for example `v0.2.0-rc.1`) never move `latest`. The deploy docs tell users to pin an exact version instead of following `latest`.
