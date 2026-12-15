# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

Every version lives in `pyproject.toml` (root, `core`, `api`, `worker`) and in
`widget/package.json` and `dashboard/package.json`. The release workflow
refuses a release whose tag does not match all of them.

## [1.0.2] - Unreleased

Collects changes until there is enough for a release. Version files stay at
1.0.1 until then.

### Changed
- `deploy/compose.yaml`: the `console-tunnel` service is now a plain
  `cloudflare/cloudflared` container, like the chat tunnel, instead of the API
  image supervising cloudflared. Each tunnel runs its own cloudflared with its
  own token. The console token must now be in `.env`
  (`CONSOLE_TUNNEL_TOKEN`); a token pasted in the dashboard is not used.
  Compose refuses to start without it, so delete the service if you don't use
  the remote console. The tunnel stays connected; the admin API still refuses
  console requests while remote access is off. The compose changes also work
  with the 1.0.1 images.
- The dashboard's console listener (container port 8088) is published on the
  host at `CONSOLE_BIND:CONSOLE_PORT` (default `127.0.0.1:8095`). Point the
  console hostname in Cloudflare at the host's LAN address, for example
  `http://192.168.1.40:8095`, instead of `http://dashboard:8088`: looking up
  the compose service name from the connector was unreliable. Set
  `CONSOLE_BIND` to the LAN IP, never a public address. `CONSOLE_PORT` must
  differ from `DASHBOARD_PORT` when both use the same address.
- The "Tunnel connector" check under Access and security shows "Not checked"
  with a pointer to `docker compose logs console-tunnel`, instead of failing:
  the plain cloudflared container does not report to the console. The
  "Console domain" check still tests the whole path.

### Fixed
- Every console request got "Access denied." until remote access had been
  saved once in the dashboard, even with `CONSOLE_DOMAIN` and
  `CONSOLE_TUNNEL_TOKEN` set. Remote access is now on by default when both
  come from `.env`, and api-admin logs a line saying so at startup. A choice
  saved in the dashboard, on or off, still wins, also after restarts.
  `GET /system/remote-access` gains `enabled_from_environment`.
- Long text PDFs (for example a 188-page manual) timed out on every attempt:
  one Docling pass over all text pages took about 9 s a page on a 2-thread
  CPU, past the 20-minute limit. Text-layer pages no longer run OCR (pages
  that need it still get full-page OCR), which nearly halves the time; words
  inside figures and screenshots are no longer read on those pages. The
  conversion limit now grows with the page count: `WORKER_DOCUMENT_TIMEOUT_S`
  (1200) plus `WORKER_DOCUMENT_TIMEOUT_PER_PAGE_S` (6) per page, capped at 75%
  of `WORKER_JOB_TIMEOUT_S`, whose default rises from 1800 to 3600. Long runs
  are converted 40 pages at a time, and each pass logs its seconds per page.

## [1.0.1] - 2026-12-15

Bug fixes and abuse tooling. No migrations.

### Upgrade note
- Take the new `deploy/compose.yaml` and `.env.example`. Two optional
  settings are forwarded: `ABUSEIPDB_API_KEY` (to `api-admin`) and
  `WORKER_DOCUMENT_TIMEOUT_S` (to the worker, default 1200).
- The worker now refuses to start when `WORKER_DOCUMENT_TIMEOUT_S` is more
  than 75% of `WORKER_JOB_TIMEOUT_S`. With the defaults (1200 and 1800) this
  holds; if you lowered the job timeout below 1600, lower the document
  timeout too.

### Added
- AbuseIPDB lookups. The Requests drawer and ban details show who is behind
  an address: abuse confidence, ISP, usage type, domain, hostnames, Tor,
  report counts and the most reported abuse categories, with a link to the
  full AbuseIPDB page. Results are cached for 24 hours (the free tier allows
  1000 checks a day). Set the key in `ABUSEIPDB_API_KEY` or under Access and
  security; the environment wins. The key is stored sealed and never shown
  again. Lookups only: nothing is reported to AbuseIPDB.
- `WORKER_DOCUMENT_TIMEOUT_S`: how long one document may spend converting.
  The worker log now has one `Docling pass` line per pass with its time.
- The public API serves `/robots.txt` (disallow everything) and sends
  `X-Robots-Tag: noindex, nofollow` on the embed and unavailable pages, so
  search crawlers stop fetching `/embed/…` and filling the request log with
  header-mismatch events.

### Fixed
- Large mixed PDFs (text pages and scanned pages) failed with "The document
  took too long to convert." The first conversion pass could use the whole
  600 s budget, Docling stopped its OCR and table stages mid-page, and the
  next pass was refused. Each pass now gets only the time that is left, the
  clock starts after the worker picks the file up rather than while it waits
  for another file, and the default budget is 20 minutes.
- A document that ran out of conversion time in a single pass was kept with
  its remaining pages silently dropped. It now fails with a message that
  names the limit and how to raise it.
- The baked-in embedding model files were readable only by root, so the
  public API logged "Ignoring corrupted tree cache file … Permission denied"
  on its first chat. The api and worker images now make the model folders
  readable by the app user.

## [1.0.0] - 2026-12-15

### Breaking changes
- `SCB_DATA_DIR` must be set in `.env`. Compose no longer falls back to a
  built-in folder and refuses to start without it. `.env.example` sets
  `./data`; when upgrading, point it at the folder that already holds your
  `postgres/`, `redis/` and `media/` folders (`docker inspect` on a running
  0.x container shows it), or your data will not be found.
- Migration 0007 runs on start-up. It adds session timestamps and device
  details for the session list, two-factor recovery codes, and the remote
  console settings.
- Migration 0008 runs on start-up. It adds the signals, false-positive mark
  and lift note to bans.
- Automatic bans now need evidence (see Changed). With the default policy,
  off-topic or sensitive questions alone no longer ban anyone. Bans you set by
  hand are not affected.
- New compose service `console-tunnel`. It runs from the API image, stays idle
  until you turn remote access on in the dashboard. Its domain and token can
  go in `.env` (`CONSOLE_DOMAIN`, `CONSOLE_TUNNEL_TOKEN`) or be entered in the
  dashboard. Take the new `deploy/compose.yaml` and `.env.example` when you
  upgrade.

### Added
- New look, "Margin", across the dashboard and the chat widget, with a new
  logo: a speech bubble with a footnote mark. The logo files and brand guide
  are in `brand/`.
- Session management under Access and security: see every device signed in to
  your account, sign one out, or sign out everywhere else. Sessions now also
  end after 30 minutes without activity, on top of the 12-hour limit.
- Two-factor recovery codes: generate a set of 10 one-time codes and use one
  in place of an authenticator code at sign-in. The dashboard shows how many
  are left.
- Remote console: reach the dashboard on its own domain through its own
  Cloudflare Tunnel, behind Cloudflare Access, without touching the chat
  tunnel. Set it up and check it under Access and security.
- Separate domain and tunnel token for the admin dashboard in `.env`:
  `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN`, passed to `api-admin` and
  `console-tunnel`. Set, they win over and lock the console domain and tunnel
  token fields under Access and security, the same way `CF_ACCESS_*` lock the
  Access fields. The token is never returned by the API. Remote access is
  still switched on in the dashboard.

- Graded bans, so real visitors who ask a lot of off-topic or probing
  questions are not banned. Every scored event is soft (off topic, sensitive,
  not in the knowledge, sending too fast), medium (abusive, prompt injection)
  or hard (failed human check, forged headers, protocol violation, tampering),
  and is kept as a signal with its points and time.
- Monitor mode (`enforcement: monitor` on the Settings page): nobody is banned
  automatically; would-be bans are written to the app log as warnings and the
  visitor stays throttled.
- Seven new gateway policy settings: `enforcement` (`enforce`),
  `soft_score_cap` (30), `hard_points_for_ban` (10), `medium_events_for_ban`
  (4), `signal_window_s` (3600), `trusted_after_replies` (5) and
  `trusted_point_factor` (0.5). See `docs/configuration/gateway-policy.md`.
- Every ban has a reference such as `B-1A2B3C4D`. The widget tells a banned
  visitor that chat is paused, when to try again and the reference to quote
  to the site owner; the public API returns it as `reference` in the `blocked`
  error. The Bans page shows it, with the signals behind each ban.
- **Lift — it was a mistake** on the Bans page (or `POST /bans/{id}/lift` with
  `{"mistake": true, "note": ...}`): ends the ban, clears the address's score,
  signals and forced re-verify, and keeps the ban out of escalation and the
  permanent-ban flag.
- The score lookup on the Bans page (`GET /scores/{ip_hash}`) explains the
  score: state, hard points, medium events, good replies, trust and each
  signal.

### Changed
- How an automatic ban is decided. Soft points raise a score only up to the
  soft cap (30, below the ban threshold of 35), so they can warn and throttle
  but never ban. A score of 35 bans only with 10 hard points or 4 medium
  events in the last hour; otherwise the visitor is held at throttled. A
  visitor with 5 normal answers in the last 24 hours is trusted and gets half
  the soft and medium points. Hard points always count in full.
- `deploy/compose.yaml` is simpler: all services share the default compose
  network, and the data folder comes from `SCB_DATA_DIR` in `.env`.
- The README and getting-started guides describe a plain Docker Compose
  install.

### Fixed
- Sign-in throttling also counts failed attempts per account across all
  addresses, and counts each attempt before the password is checked, so a
  burst of parallel guesses can no longer slip past the limit. Wrong current
  passwords on a password change are throttled too.
- Client addresses come from `CF-Connecting-IP` and forwarded headers only when
  the request arrives through a trusted proxy, so they can't be spoofed to
  dodge scoring and bans.
- Dashboard cookies keep their `Secure` flag behind an HTTPS proxy or tunnel.
- Automatic bans cover only the bot the visitor was using, instead of every
  bot on the install.
- Bans lifted as a mistake no longer count towards longer bans or the
  permanent-ban flag.
- The dashboard and the chat widget fail gracefully: a lost connection, an
  expired session or an unavailable service shows a clear message and a way
  to retry instead of a blank page or a stuck spinner.
- Release images: the api, worker and dashboard images upgrade their OS
  packages at build time, so fixable HIGH and CRITICAL findings in the base
  images (glibc, OpenSSL, zstd, musl, BusyBox, curl, libxml2, libxslt, expat,
  zlib, Brotli) no longer block the release scan.
- Release workflow: each architecture's image is scanned for its own platform.
  The arm64 image was scanned as linux/amd64 and failed with "no child with
  platform linux/amd64". All digests are now scanned before the job fails, so
  one run shows every finding.

## [0.1.3] - 2026-12-11

### Upgrade note
- Migrations 0005 and 0006 run on start-up (0006 enables the `pg_trgm`
  extension). Re-ingest your sources afterwards: existing chunks keep working,
  but only re-ingested sources get the cleaner text, context lines, sections and
  the knowledge graph.

### Fixed
- Occasional "Bad Gateway" (502) in the chat: the public API kept idle connections
  for 5 seconds while the Cloudflare tunnel reuses them for 90, so a message sent
  after a pause could land on a closed connection. Idle connections now stay open
  for 120 seconds, and the tunnel waits for the API to be healthy before it starts.
- The chat's Turnstile check no longer gives up when it expires, times out or hits a
  passing error: Cloudflare refreshes and retries it, and a check that does fail
  can be retried with the next message.
- A scanned PDF page whose only text OCR reads as a heading is no longer dropped,
  and picture placeholders no longer become knowledge chunks.
- Small sections are no longer merged across headings, so one flagged line cannot
  hold back a neighbouring section's clean text.
- Passages with near-identical embeddings but different words (for example two
  plans with different prices) are both kept.
- Saving a bot in the dashboard failed with "Extra inputs are not permitted" on
  `config.diagrams` and `config.cache`: the update schema lacked both fields. A
  test now keeps it in step with the bot configuration.
- An owner testing their own embed could get their IP banned: a Referer from a
  listed but inactive origin (such as `http://localhost` on a production
  server) was scored as a header mismatch. It is still refused, but logged as
  `origin-inactive` and never scored. The allowed-origins hint explains that
  paths never matter, `www` is a separate origin, and localhost only works off
  production.
- Visitors saw raw Markdown (`**`, `[label](url)`, list markers) in answers.
- Correct answers with numbered lists or Markdown were marked `grounding:
  failed`; an embedder failure during grounding could crash the request.

### Added
- The chat widget renders a safe Markdown subset in bot replies: bold, italic,
  lists, inline code and https links, built as DOM nodes. Links hiding another
  host, quotes or non-https targets fall back to plain text.
- Knowledge graph (migration 0006): crawled pages and their links, entities from
  JSON-LD, the heading tree, link anchors and repeated terms, their mentions and
  relations. Answers may pull in up to 4 extra approved chunks about entities in
  the question or on linked pages. The dashboard trace shows why each passage
  was added. See Knowledge, Ontology.
- `WORKER_PAGE_IMAGES` (off by default) keeps a picture of each PDF page with
  text, so answers can show the page. Every image waits for approval, so with it
  on every PDF lands in review.
- Research notes on the knowledge pipeline in
  `docs/internals/knowledge-pipeline-research.md`.

### Changed
- Web pages are cleaned before chunking: only the main content is kept; nav,
  header, footer, menus, cookie banners and blocks repeated across a crawl are
  dropped; charsets are detected; relative links are resolved; glued words are
  fixed; JSON-LD FAQs become question and answer chunks.
- PDFs are checked page by page and only pages with a missing or broken text
  layer are read with OCR (one full OCR pass when that would mean many runs).
- Chunks are section-aware, about 400 tokens with overlap inside a section,
  tiny pieces merged, never just a heading or a list of links, and carry a
  "Title > Section (page | URL)" context line in what gets embedded and
  searched (migration 0005).
- Retrieval takes 50 + 50 candidates, drops navigation and duplicate chunks,
  picks 10 passages with MMR (was 6), and adds each passage's neighbours or its
  heading section, built at question time from approved chunks only, within a
  separate 10,000-character context budget.
- The answer brief asks for complete, structured answers that use every
  relevant passage, in light Markdown. The judge sees the same context.
- Source metadata stored per crawl is capped at 256 KB.

## [0.1.2] - 2026-12-10

### Added
- Answer cache: a session's first question that matches an earlier grounded
  answer, exactly after normalising or as a near-duplicate by embedding
  similarity, is answered from Redis without calling the model. Every gate
  (Turnstile, rate limits, bans, input guard, spend cap) still runs first. Hits
  are logged with `cache_hit` and cost $0. The cache clears itself when a bot's
  knowledge or settings change, expires within `RETENTION_DAYS`, and has
  per-bot settings plus `GET /bots/{id}/cache` and `POST /bots/{id}/cache/clear`.
- Mermaid diagrams in answers (flowchart, sequence, state), built only from the
  knowledge base and checked by the grounding check and judge like any other
  answer text. A per-bot "Diagrams in answers" switch (on by default). The chat
  iframe loads mermaid 12.4.1 only when a diagram first appears, renders in
  strict mode, rebuilds the SVG from an allow-list, and keeps the embed CSP
  unchanged (no `unsafe-inline`, no `unsafe-eval`). Anything refused shows as
  text. The dashboard Playground and trace render diagrams too.
- Model prices update themselves: the worker downloads the latest genai-prices
  catalog at start-up and daily, validates it strictly, and keeps the last good
  catalog on any failure. Every model without a manual price uses it. The
  pricing tab shows Auto / Manual override / Missing price, the last refresh,
  "Refresh now", "Revert to auto", models in use, and model-name autocomplete.
  New `auto_price_updates` setting (on by default).
- Two-factor sign-in is optional: users without it can "Skip for now" at login
  (re-checked on the server) and set it up or turn it off later from Your
  account. Anyone enrolled is always asked for a code. It can be required per
  user on the Users page or for everyone in Settings. Migration 0004 adds
  `admins.totp_required`.

### Changed
- Knowledge files can be up to 1 GB (was 25 MB). Uploads stream to
  `MEDIA_DIR/.staging` in 1 MB pieces, are hashed and checked there, then
  renamed into place, so a big file costs disk space rather than RAM. The
  dashboard sends one file per request and shows which file is uploading, and
  nginx streams uploads to the API instead of buffering them. The worker holds
  one file in memory while converting, so raise `WORKER_MEMORY` for files near
  1 GB.
- The widget bundle is an ES module (`<script type="module">`) with hashed
  chunks served from `/static/widget/`.

## [0.1.1] - 2026-12-10

### Upgrade note
Data moved from named Docker volumes to bind mounts under `SCB_DATA_DIR`
(a fixed folder on the host by default). Copy the old volumes across before you
redeploy, or the stack starts with an empty database. The exact commands are in
"Upgrading from 0.1.0 to 0.1.1" in `docs/operations/upgrades.md`.

### Changed
- The one-shot `migrate` container is gone, so compose managers no longer report
  the stack as unhealthy because of an exited service. `api-admin` now runs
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
- Compose stack, multi-arch GHCR images, Cloudflare tunnel guide.
- Restyled chat widget: readable auto-contrast colours, transparent bubble frame,
  avatar header, typing indicator, image cards, auto-growing composer, and a
  local design preview (`npm run preview` in `widget/`).
- Pre-release lab test kit: build-from-source compose override, smoke test
  script, host test page, and a runbook; a public bubble test page at `/demo/`.
- Release images build natively per architecture and only after CI passes.
