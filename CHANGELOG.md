# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

Every version lives in `pyproject.toml` (root, `core`, `api`, `worker`) and in
`widget/package.json` and `dashboard/package.json`. The release workflow
refuses a release whose tag does not match all of them.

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
