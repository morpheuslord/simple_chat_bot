# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

Every version lives in `pyproject.toml` (root, `core`, `api`, `worker`) and in
`widget/package.json` and `dashboard/package.json`. The release workflow
refuses a release whose tag does not match all of them.

## [0.1.1] - 2026-12-10

### Upgrade note
Data moved from named Docker volumes to bind mounts under `SCB_DATA_DIR`
(default `/root/simple_bot_data`). Copy the old volumes across before you
redeploy, or the stack starts with an empty database. The exact commands are in
"Upgrading from 0.1.0 to 0.1.1" in `docs/operations/upgrades.md`.

### Changed
- The one-shot `migrate` container is gone, so Komodo no longer reports the
  stack as unhealthy because of an exited service. `api-admin` now runs
  `scb-api serve admin --migrate`, and `api-public`, `worker` and `dashboard`
  wait until it is healthy. `scb-api migrate` still works for manual runs.
- Postgres, Redis and media data live in host bind mounts (`postgres/`,
  `redis/`, `media/`) under `SCB_DATA_DIR`. `api-admin` starts as root only to
  hand `media/` to the app user (uid/gid 10001), then drops root before it
  migrates or serves.
- Dashboard redesign: self-hosted IBM Plex type, real light and dark themes,
  grouped sidebar, hairline readouts, sticky table headers, and clearer
  loading, empty and error states. "Admins" is now "Users" at `/users`.
- The bot editor is split into steps, with a sticky live preview that follows
  the field you are editing and switches between launcher, teaser and open
  panel, light and dark, and desktop and mobile.
- The loader sizes the chat frame from the bot's look through a new
  `scb:layout` message, and follows the bot's bubble position unless the page
  sets `data-position`.

### Added
- Dashboard users with roles: `owner`, `editor`, `viewer`, or `custom` with a
  none/view/edit level for each of nine areas. Every admin API route checks it.
  At least one active owner always remains, nobody changes their own access,
  non-owners cannot hand out more than they have, and access changes end that
  user's sessions. Migration 0003 makes every existing admin an owner.
- Bot look options: font style and size, corner rounding, bubble or flat
  messages, density, shadow, panel size and screen offset, header style,
  subtitle and logo toggle, launcher shape, size, label and icon, optional
  user-bubble, bot-bubble and header colours (kept readable automatically), up
  to four starter questions, and a dismissible teaser beside the closed
  launcher. Existing bots look exactly as before.
- The smoke test fails on any exited container and checks that `api-admin`
  migrated, dropped root and owns the media folder.

## [0.1.0] - 2026-12-09

First release.

### Added
- Multi-bot, source-locked chat platform delivered as a floating chat bubble
  (static loader script + locked iframe).
- Three-layer public protection: browser-enforced source lock, Cloudflare
  Turnstile bound to server challenges, short-lived server-signed session keys.
- Score-based escalating bans, IPv6 /64 grouping, exempt networks, per-IP and
  per-bot rate limits, daily spend caps.
- Single-pass answer pipeline on Pydantic AI (native provider APIs, thinking
  off), grounding and sensitivity check with an LLM judge only when flagged.
- OCR-capable ingestion with Docling: web pages, PDF, DOCX, PPTX, XLSX, CSV,
  TXT, MD, HTML and images; figure extraction; sensitivity screening and a
  review queue.
- Private admin dashboard: bots, knowledge, requests, bans, model playground,
  test sets, cost analysis and calculator.
- Komodo-ready compose stack, multi-arch GHCR images, Cloudflare tunnel guide.
- Restyled chat widget: readable auto-contrast colours, transparent bubble frame,
  avatar header, typing indicator, image cards, auto-growing composer, and a
  local design preview (`npm run preview` in `widget/`).
- Pre-release lab test kit: build-from-source compose override, smoke test
  script, host test page, and a runbook; a public bubble test page at `/demo/`.
- Release images build natively per architecture and only after CI passes.
