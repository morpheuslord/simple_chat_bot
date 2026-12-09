# Docs site

This site is built with [MkDocs](https://www.mkdocs.org/) and the [Material for MkDocs](https://squidfunnel.github.io/mkdocs-material/) theme, and published to GitHub Pages at <https://morpheuslord.github.io/simple_chat_bot/>.

!!! info "About the tooling"
    Material for MkDocs is in maintenance mode: it gets critical fixes and security updates until 5 May 2027, and its authors now build a successor called Zensical, which reads the same `mkdocs.yml`. Material still builds this site. The `docs` dependency group pins `mkdocs` below 2 (`>=1.6,<2`) and Material below 10, because MkDocs 2.0 drops the plugin system the theme depends on.

## One-time GitHub setup

Pages must use **GitHub Actions** as its source:

1. Repository **Settings**, **Pages**.
2. Under **Build and deployment**, set **Source** to **GitHub Actions**.

Without this the deploy job fails with a permissions or "Pages not enabled" error.

## How it publishes

```mermaid
flowchart LR
    P["Every push to main"] --> B["build job<br/>uv sync --only-group docs<br/>mkdocs build --strict"]
    B --> U["upload-pages-artifact"]
    U --> D["deploy job<br/>deploy-pages"]
    D --> S["GitHub Pages site"]
    W["workflow_dispatch"] --> B
```

The workflow is `.github/workflows/docs.yml`. It runs on **every push to `main`**, with no path filter, so the site never lags behind the code it documents (and it can also be started by hand with `workflow_dispatch`). It uses `permissions: contents: read, pages: write, id-token: write` and `concurrency: pages` with `cancel-in-progress: false`, so two deploys never overlap and a running deploy is never cancelled.

`--strict` turns every warning (broken link, missing page, bad anchor) into a failure, so a broken docs change never reaches the live site.

## Build locally

```bash
uv sync --only-group docs
uv run --only-group docs mkdocs serve             # http://127.0.0.1:8000
NO_MKDOCS_2_WARNING=1 uv run --only-group docs mkdocs build --strict
```

## What is published

| Source | Site location |
|---|---|
| `docs/**` | the pages, nav is in `mkdocs.yml` |
| `docs/admin-api.md` | Admin API reference |
| `docs/superpowers/specs/...` | included in **Internals, Design spec** with snippets |
| `CHANGELOG.md` | included in **Changelog** with snippets |
| `docs/superpowers/**` | **excluded** from the site itself (plans are build inputs, not pages) |

## Writing pages

- Add the page under `docs/` and to the `nav` in `mkdocs.yml`.
- Diagrams are fenced ` ```mermaid ` blocks. They render in the browser and follow the light and dark theme.
- Use admonitions (`!!! note`), tabs (`=== "Title"`) and tables freely.
- Link between pages with relative `.md` paths. `--strict` checks them.

## Troubleshooting the docs build

| Symptom | Cause |
|---|---|
| Deploy job: "Get Pages site failed" | Pages source is not set to GitHub Actions |
| Build fails: "doc file ... contains a link ... not found" | A relative link is wrong |
| A diagram shows as text | Syntax error in the Mermaid block. Test at mermaid.live |
| `PyYAML` tag error on the Mermaid fence | Keep the `!!python/name:` line in `mkdocs.yml` exactly as is |
