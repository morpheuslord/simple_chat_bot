# Source-Locked Chatbot Platform — Design

Date: 2026-12-09
Repo: `git@github.com:morpheuslord/simple_chat_bot.git`
Status: draft, awaiting approval

Items marked **[call]** are decisions made during design that the owner did not
explicitly choose; they can be changed before planning.

---

## 1. Intent and why

Off-the-shelf website chatbots are not source-aware: they wander into general
knowledge, hallucinate, and cost money per seat. We want a self-hosted platform
where anyone can spin up a chatbot that answers **only** from a knowledge base
they load, using the cheapest available models from any provider.

The first deployment is personal: the owner runs it on their own server and
embeds a bot in their employer's public website. The bot is a **technical
salesperson**: it explains the product, how it works, and how it keeps
customers secure, using text and images from the knowledge base, and nudges
visitors toward a next step. It must never reveal security weaknesses,
company secrets, code internals, or insider information.

The host website is a free, static Vercel site with no backend, no workers,
and nowhere safe to keep a secret. So the platform must protect itself without
any secret on the host site, and must make itself useless as a free
general-purpose ChatGPT.

The honest security stance, agreed during design: anything that runs in a
visitor's browser is public, so no frontend key can be hidden. Instead the
platform makes abuse **expensive** (browser-enforced source lock + human
verification + short-lived server-signed sessions), **pointless** (answers
nothing outside the knowledge base), and **visible** (every request logged,
scored, and bannable from a private dashboard).

## 2. Goals, non-goals, anti-goals

### Goals
- Multiple bots per installation. Each bot has its own identity, persona and
  purpose, knowledge base, allowed host sites, look, models, and limits.
- Delivered as a floating chat bubble: one static loader script on the host
  page opens a locked iframe. The loader and the iframe are the only public
  surface.
- No keys or secrets in the loader, iframe, or host page.
- Cloudflare Turnstile human verification, bound to server-issued challenges so
  tokens cannot be requested or reused out of band.
- Visitor IP collected for rate limiting, scoring, bans, and triage.
- Extremely strict request protocol with score-based, escalating bans.
- Answers limited to pleasantries and the bot's knowledge base, found through
  an agent that searches the knowledge base, then checked against the sources
  before sending.
- Technical-sales persona; sensitive topics get a deflection that points to a
  human contact.
- Knowledge loaded from the dashboard, with OCR: web pages (single URL or
  crawl), PDF including scanned, DOCX, PPTX, CSV, XLSX, TXT, MD, HTML, and
  images. Figures are extracted so the bot can show them to visitors.
- Knowledge is English; the bot can reply in the visitor's language when asked.
- Provider-agnostic through Pydantic AI, using each provider's native API
  (OpenAI Responses API, Anthropic Messages API, Google Gemini API, etc.), not
  the generic Chat Completions API where a native one exists.
- Private management dashboard, optionally exposable.
- Deployable by pulling prebuilt images from GitHub Container Registry (GHCR)
  with a compose file usable directly by any compose tool. No building on the host.

### Non-goals (v1)
- Hosting the platform as a multi-customer SaaS (one owner per installation;
  many bots per installation is in scope).
- Streaming token-by-token answers (answers are checked before sending).
- Collecting leads (names, emails) inside the chat **[call]** — the bot points
  to configured call-to-action links (book a demo, contact sales) instead,
  which keeps visitor personal data out of the system.
- Multilingual knowledge bases or multilingual search.
- AI-written descriptions of images during ingestion (optional later; OCR and
  captions only in v1).
- Pushing bans to Cloudflare's firewall automatically (documented manual WAF
  rules only).
- A direct browser-to-API mode for host sites (iframe only).
- Legacy binary Office formats (`.doc`, `.xls`, `.ppt`) **[call]** — they need
  LibreOffice (very large image); the dashboard asks for the modern format.

### Anti-goals (would be a failure even if it works)
- The bot answering general questions, writing code, translating arbitrary
  text, or role-playing — i.e. being usable as a free LLM.
- The bot revealing security issues, loopholes, credentials, internal
  hostnames, code secrets, or insider information.
- The bot stating something false to protect the company (e.g. "we have no
  security issues"). Deflect, never deny.
- Any secret (provider key, Turnstile secret, signing key) reaching a browser.
- The dashboard being reachable from the internet without the owner opting in.
- Costs running away: any path that spends provider tokens without passing
  verification, limits, and the spend cap.
- Answers that state facts not present in the bot's knowledge base.

## 3. Constraints

- Host site: static Vercel, no server code. It adds only a `<script src>`
  loader tag (an `<iframe>`-only fallback is also supported).
- Runs on the owner's own Docker host; images from GHCR; multi-arch
  (`linux/amd64`, `linux/arm64`) **[call]** since self-hosted hardware varies.
  CPU only, no GPU assumed.
- Public ingress only through a named Cloudflare Tunnel on the owner's domain.
- Python ≥ 3.12; Pydantic for all data models and settings
  (`pydantic-settings`); Pydantic AI (v2 line) for every model interaction.
  Fast-moving dependencies (Pydantic AI, Docling) are pinned to exact versions.
- Code style (owner's standing rules): object-oriented, properly abstracted;
  extend existing classes rather than adding loose helpers; human, plain
  comments and docstrings; tests cover good, bad, expected-error, unexpected,
  absurd, and hostile inputs.
- Git: single-author commits, no AI attribution lines; `.claude/` ignored.
- Visitor IPs and chat logs are personal data (GDPR and similar). Retention
  must be bounded and configurable, and the widget shows a short notice.
- Licences: avoid AGPL/GPL and restrictive model licences in the shipped
  images (rules out PyMuPDF, Marker weights, MinerU's terms).

## 4. Approaches considered

### Stack
| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | Python (FastAPI) + Postgres/pgvector + Redis; React dashboard; plain-TS widget | Two languages; best document parsing and provider SDKs | **Chosen by owner** |
| B | All TypeScript (Node) + Postgres/pgvector + Redis | One language; weaker PDF/Excel parsing hurts knowledge quality | Rejected |
| C | Existing platform (Dify, Flowise, AnythingLLM) | Fast start, but no control over request handling, Turnstile binding, scoring bans, or public surface | Rejected — defeats the purpose |

### Model layer
- **Pydantic AI agents (chosen by owner).** Native API per provider, typed
  structured output with validators and retries, function tools with
  dependency injection, usage and cost limits, fallback models, guardrails,
  and first-class test models. Room to grow into more agentic features later.
- Hand-written provider adapters over Chat Completions — rejected by owner as
  too weak and too much to maintain.

Note from research: Pydantic AI does **not** ship a ready-made knowledge-base
or vector-search tool. Its built-in file search only works with
provider-hosted vector stores (OpenAI, Gemini, xAI), which conflicts with a
self-hosted, provider-agnostic design. So the knowledge-search tool is ours: a
Pydantic AI function tool over Postgres, the pattern its own pgvector RAG
example uses.

### Ingestion
- **Docling (chosen, [call]).** MIT licence; all listed formats; RapidOCR on
  CPU; layout and table structure; figure extraction with captions, page and
  position; token-aware chunking; models can be baked into the image; amd64
  and arm64. Cost: a large image (~3–5 GB) and slow OCR on small ARM boards.
- Unstructured — fallback if Docling fails on real documents; weaker tables,
  character-based chunking, Tesseract system packages.
- Marker / MinerU — rejected for licence terms (model weights / attribution
  and termination clauses) and heavier requirements.
- DIY PyMuPDF + OCR — rejected: AGPL, and we'd rebuild layout, tables and
  chunking ourselves.

### Rejected security ideas (recorded so they aren't re-proposed)
- **Hidden frontend keys / multi-key client schemes** — any key the browser can
  compute, an attacker can compute by running the same code.
- **Allowlisting Vercel IPs / the host site's IP** — with a static site, chat
  requests come from visitors' browsers, never from Vercel; Vercel IPs are
  shared by every Vercel customer.
- **Direct browser-to-API mode** — weaker source lock (only a forgeable
  `Origin` header) than the iframe's browser-enforced embedding lock.
- **postMessage handshake with the host page** — a host page without our script
  can't answer it; browser-set signals are used instead (§7.3).

## 5. Architecture

```
                         Internet
                            │
                   Cloudflare (Turnstile, optional WAF rules)
                            │  named tunnel: chat.<domain> only
                            ▼
 ┌──────────────────────── your host (compose stack) ──────────────────────┐
 │  cloudflared ──▶ api-public :8080   (loader, embed page, widget assets, │
 │                     │                session, chat, signed media)        │
 │                     ├──▶ Redis      (sessions, challenges, counters,     │
 │                     │                scores, ban mirror, job queue)      │
 │                     ├──▶ Postgres   (bots, knowledge + pgvector, images, │
 │                     │   (pgvector)   request log, bans, settings)        │
 │                     └──▶ LLM providers via Pydantic AI (outbound HTTPS)  │
 │                                                                          │
 │  worker  ──▶ ingestion (Docling + OCR, chunk, screen, embed), crawls,    │
 │             retention cleanup, signing-key rotation                      │
 │                                                                          │
 │  dashboard (nginx: React SPA) ──proxy /api──▶ api-admin :8081            │
 │    published on localhost/LAN only by default                            │
 └──────────────────────────────────────────────────────────────────────────┘
 Media (logos, knowledge images) stored on a named volume shared by
 api-public, api-admin, and worker.
```

**Process roles.** The API image starts in one of three roles **[call]**:
- `public` — the internet-facing FastAPI app. Contains *only* the routes in
  §7.2. Admin routes are not mounted in this process at all, so a routing
  mistake cannot expose them.
- `admin` — the dashboard's FastAPI app. Never routed by the tunnel by default.
- `migrate` — runs database migrations then exits (one-shot service).

The **worker** is a separate, heavier image (Docling, OCR, and its models)
so the internet-facing API image stays small and has fewer dependencies to
attack.

The public app's port is **not published to the host**; only `cloudflared`
reaches it over the compose network. This is what makes trusting
`CF-Connecting-IP` safe (§7.1).

## 6. Bots

A bot is the unit of identity. Its public ID is a random, non-guessable slug
(e.g. `b_7Kq2...`).

Per-bot configuration (all editable in the dashboard):
- **Identity:** name, internal notes, enabled/disabled.
- **Persona and purpose:** what the bot is for, the product it sells, the
  topics it covers, tone (default: knowledgeable, friendly technical
  salesperson), things to emphasise, and extra instructions.
- **Sales:** call-to-action links (e.g. "Book a demo", "Contact sales") the bot
  may suggest, and the human contact used in deflections.
- **Restricted topics:** plain-language list plus keyword/pattern list of
  things the bot must deflect (on top of the built-in sensitive categories:
  security weaknesses, vulnerabilities, credentials, internal infrastructure,
  source code internals, unreleased plans, insider information, pricing
  negotiations unless in the knowledge base).
- **Deflection message:** persona-styled, e.g. "That's not something I can go
  into here — our team at <contact> can help with that." Never a denial.
- **Allowed host origins:** exact origins (`https://www.company.com`), plus an
  explicit `*.company.com` subdomain form **[call]**.
- **Look:** logo, bubble icon and position (bottom-right/left), title, accent,
  background and text colours, greeting, input placeholder, privacy notice,
  light/dark/auto.
- **Pleasantry replies:** canned responses for greetings, thanks, goodbyes
  (no model call; can't deviate).
- **Models:** provider + model for answers and for the judge (both may be the
  same cheap model); optional fallback model. Only models that can run with
  thinking off are selectable in single-pass mode (§8.2).
- **Limits:** max message length, messages per session before re-verify,
  per-IP and per-bot rates, daily spend cap (USD), history turns kept,
  output token cap and answer timeout.
- **Scoring:** event weights (defaults in §9). Ban thresholds are install-wide,
  set in Settings, because the score is one per IP across all bots **[call]**.
- **Ban scope:** install-wide by default **[call]**.

## 7. Public surface and session protocol

### 7.1 Trusting the visitor IP
The visitor IP is read **only** from `CF-Connecting-IP`, and only because the
public app is reachable solely via `cloudflared`. If the header is missing, the
request is rejected. Raw IPs go to Postgres for triage (with retention); Redis
keys use a keyed hash of the IP.

### 7.2 Public endpoints (complete list)
| Method | Path | Purpose |
|---|---|---|
| GET | `/loader.js` | Static loader: draws the bubble, opens the iframe |
| GET | `/embed/{bot_id}` | Embed page (HTML) |
| GET | `/static/widget/*` | Widget JS/CSS (versioned, immutable cache) |
| GET | `/media/{bot_id}/logo` | Bot logo and bubble icon |
| GET | `/v1/media/{image_id}` | Knowledge image, only with a valid short-lived signature (§8.6) |
| POST | `/v1/session/challenge` | Start verification |
| POST | `/v1/session/verify` | Turn a Turnstile pass into a session key |
| POST | `/v1/chat` | Send one message, get one answer |

Every other path returns 404 with no body. No OpenAPI or `/docs` routes in the
public app.

### 7.3 Layer 1 — source lock
**Loader.** The host adds:
```html
<script src="https://chat.<domain>/loader.js" data-bot="b_7Kq2..." async></script>
```
The loader holds no secrets. It creates a bubble button and, when clicked,
an iframe pointing at `/embed/{bot_id}`, and resizes the iframe between
closed (bubble only) and open (panel). It accepts only `open`, `close`, and
`resize` messages from the iframe's exact origin. An `<iframe>`-only
embedding (fixed panel, no bubble) is also supported for hosts that allow no
script.

**Embed page.** `GET /embed/{bot_id}`:
1. Bot must exist and be enabled; otherwise a neutral "chat unavailable" page
   (same for unknown IDs, so IDs can't be probed).
2. `Content-Security-Policy: frame-ancestors <bot's allowed origins>` —
   browsers refuse to render the chat inside any other site. The page's CSP
   also forbids inline and third-party scripts except Turnstile.
3. Request must have `Sec-Fetch-Dest: iframe`, and its `Referer` origin must be
   in the allowed list. Failures serve the unavailable page and add score
   (§9). (Browser-set headers stop casual misuse; scripts can forge them,
   which is why layers 2–3 exist.)
4. The page embeds a short-lived **embed ticket**: HMAC-signed
   `{bot_id, parent_origin, ip_hash, issued_at}`, valid 10 minutes. Not a
   secret; it ties the next steps to this load, IP, and parent origin.
5. In the browser, the widget also checks `location.ancestorOrigins` (where
   supported) and `document.referrer` against the allowed origins, and stays
   inert on mismatch.

### 7.4 Layer 2 — Turnstile bound to a server challenge
Verification is lazy **[call]**: it starts when the visitor first opens the
chat, not when the page loads, so ordinary browsing never touches challenge
limits or scores. A visitor with a live session (§7.5) isn't challenged again
when moving between host pages.

1. Widget calls `POST /v1/session/challenge` with the embed ticket. Server
   checks ticket signature/expiry, IP hash match, IP not banned, per-IP
   challenge rate (default 5 per 10 min), then stores a challenge in Redis
   (TTL 120 s): `{challenge_id, nonce, bot_id, ip_hash, ua_hash,
   parent_origin}`.
2. Widget renders Turnstile with `action = "chat"` and `cData = nonce`.
3. Widget calls `POST /v1/session/verify` with `{challenge_id,
   turnstile_token}`. Server atomically consumes the challenge (single use),
   calls Turnstile siteverify with the secret and `remoteip`, and requires:
   `success`, `hostname == chat.<domain>`, `action == "chat"`,
   `cdata == nonce`, IP hash and UA hash unchanged.
4. Any failure → no session, score added.

A Turnstile token solved anywhere else, for another challenge, or replayed is
useless; challenges can't be farmed faster than the per-IP rate.

### 7.5 Layer 3 — time-bound session key
On successful verify the server creates a session in Redis and returns a
**session key**: HMAC-SHA256 signed `{sid, bot_id, ip_hash, ua_hash, exp, kid}`.
- Lifetime: 10 minutes idle, 30 minutes absolute **[call]**.
- Message budget: N messages per session (default 10), then re-verify.
- Signing keys live only on the server, rotate daily; the previous key is
  accepted until its tokens expire (`kid` selects the key).
- Kept in the iframe's own `sessionStorage` **[call]** (no cookies — cross-site
  iframes increasingly have cookies blocked). Browsers partition this storage
  per host site and per tab, so the host page can't read it; it survives
  navigation between host pages in the same tab (the conversation continues)
  and disappears when the tab closes. The strict CSP protects it.

### 7.6 Chat request checks
`POST /v1/chat` with `Authorization: Bearer <session key>` and `X-Seq: <n>`:
1. Body ≤ 2 KB, `Content-Type: application/json`, exactly `{"message": "<str>"}`
   validated by a strict Pydantic model (`extra="forbid"`, strict types).
2. `Origin` must be the chat domain itself; `Sec-Fetch-Site: same-origin`.
3. Key signature, expiry, session exists, ip_hash and ua_hash match, bot
   matches, `X-Seq` equals last + 1 (atomic in Redis — blocks replay and
   parallel flooding), message budget left, score below block threshold, IP
   not banned, bot under its rate and spend cap.
4. Then the message pipeline (§8).

Responses never reveal which check failed beyond a coarse code
(`reverify`, `slow_down`, `blocked`, `unavailable`).

## 8. Message pipeline

All model work goes through Pydantic AI. Stages run in order; any stage can
end the request with a canned reply.

### 8.1 Input guard (no model call)
- Unicode NFKC normalise; strip control/zero-width characters; collapse
  whitespace; enforce max length (default 500 chars).
- Rule-based detectors for obvious manipulation: role/system tags, "ignore
  previous instructions"-style phrases, requests for the prompt, long
  base64/hex blobs, code blocks, excessive URLs. Built-in rules plus a
  per-bot extra pattern list.
- Simple pleasantry matcher → canned reply, no model call.
- Implemented as Pydantic AI input guardrails (from `pydantic_ai_harness`) or
  an equivalent class in our pipeline if that package doesn't fit **[call:
  builder confirms]**.

### 8.2 Answer mode: single pass (default)
The owner's rule: answers must be **quick and correct**, with no long
multi-call agent loops and no model "thinking". So the default answer mode,
set install-wide in Settings, is **single pass**:
- **Exactly one model call per visitor message** on the normal path. The
  judge (§8.4) adds a second call only when the cheap check flags something.
- **Reasoning/thinking is turned off** on every model: no extended thinking
  on Anthropic, lowest/no reasoning effort on OpenAI reasoning models, zero
  thinking budget on Gemini, and the equivalent elsewhere. The `ModelFactory`
  (§11) applies the right per-provider setting; a model that can't turn
  thinking off is marked "not single-pass capable" in the dashboard and
  can't be selected in this mode **[call: builder maps the exact Pydantic AI
  settings per provider]**.
- Low output token cap and a request timeout (default 15 s) per call.
- **Agentic mode** (the model may call `search_knowledge` itself, several
  times) stays available as an opt-in per bot for future use, off by default.
  It is not built in v1 beyond the interface **[call]**.

### 8.3 Retrieve, then one call
1. **Retrieve first, on the server, no model involved:** hybrid search
   (§10.6) over **approved** chunks, using the visitor's message plus the
   previous visitor turn, so follow-ups like "how much does that cost?"
   still find the right passages. Returns top passages with IDs, and IDs of
   approved images linked to them.
2. **One Pydantic AI call** with `output_type = ToolOutput(Reply)`. The model
   gets the bot's instructions (persona, purpose, sales CTAs, restricted
   topics, deflection rule, "answer only from these passages", "reply in the
   visitor's language"), the retrieved passages, the knowledge topic summary,
   recent turns, and the message — passed as quoted data, never as
   instructions. It labels and answers in the same call:
   `Reply = {label, language, answer, cited_passage_ids, image_ids}` with
   `label` ∈ `pleasantry`, `answered`, `not_in_knowledge`, `off_topic`,
   `sensitive`, `injection`, `abusive`.
3. **Routing on the label:** `answered` → grounding check (§8.4).
   `pleasantry` → the bot's canned reply. `not_in_knowledge` → "I don't have
   that information" plus the CTA/contact. `off_topic` / `injection` /
   `abusive` → refusal message, score added. `sensitive` → deflection message.
   For every label except `answered`, the model's own text is **discarded**
   and the configured message is sent, so it can't drift.
4. **Output validator:** for `answered`, `cited_passage_ids` is non-empty and
   a subset of the retrieved IDs, `image_ids` are linked to cited passages,
   and the length is within the cap. Default output retries: **0**, so a
   failure sends the "not in knowledge" reply instead of a second call,
   keeping answers fast **[call; settable to 1]**.
5. **Limits:** `UsageLimits(request_limit=1)` plus token and `cost_limit` per
   run; spend recorded from `RunUsage` against the daily cap.

The cost of this design: off-topic and injection messages that get past the
rule-based guard still use one model call with the passages attached.
Prompt caching on the fixed instructions keeps that cheap, and the scoring
bans stop repeat offenders quickly.

### 8.4 Grounding and sensitivity check (no model call first)
A cheap comparison runs on every `answered` reply:
1. Split the answer into sentences; skip pleasantry and CTA sentences.
2. Each remaining sentence must be similar enough to at least one cited
   passage (embedding similarity with the local model) **and** share enough
   content words with it.
3. "Hard facts" — numbers, percentages, prices, versions, dates, URLs,
   emails, product and feature names — must appear in the cited passages (or
   the bot's own config, e.g. the contact address).
4. Sensitivity scan: secret-like patterns (keys, tokens, private IPs,
   internal hostnames, file paths, stack traces), vulnerability language
   (CVE, exploit, bypass, misconfiguration…), and the bot's restricted
   keywords.

If everything passes, the answer is sent. If anything is flagged, a cheap
**judge agent** (Pydantic AI, structured output `{verdict, problem_sentences}`,
verdict ∈ `ok`, `unsupported`, `sensitive`) reviews it:
- `ok` → send.
- `unsupported` → drop the problem sentences if the rest still answers the
  question, otherwise send the "not in knowledge" reply.
- `sensitive` → send the deflection message.

Non-English answers always go to the judge **[call]**, because the local
embedding model is English-only and can't compare them to the sources.

### 8.5 Usage recording
Every stage that calls a model (the answer call, the judge, and query
embedding) records a usage row: stage, provider, model, input /
output / cache tokens, number of model requests and tool calls, cost, and
latency. Pleasantries and rule-based refusals record a zero-cost row, so
cost-per-message figures include the cheap paths. The same pipeline runs in
**test mode** for the dashboard's playground (§12.3): identical stages,
optional model overrides, results returned in full detail, usage stored as
test spend instead of visitor traffic.

### 8.6 History
Last K turns (default 4) kept in Redis per session as Pydantic AI messages
(serialised with `ModelMessagesTypeAdapter`), sanitised on load, trimmed by a
history processor, deleted when the session ends. Durable
copies exist only in the request log (§13) under retention.

### 8.7 Images in answers
The widget renders `image_ids` under the answer as thumbnails with captions
(click to enlarge). Each image URL is signed per session and expires with the
session, so images can't be hot-linked or bulk-scraped.

## 9. Scoring and bans

Score is tracked per IP (and per session). It decays with a half-life
(default 1 hour) **[call]**.

Default event weights (per-bot editable):

| Event | Points |
|---|---|
| off_topic | 2 |
| sensitive (probing restricted topics) | 3 |
| not_in_knowledge | 0 |
| rate limit hit | 3 |
| failed verification / bad embed ticket | 4 |
| header or origin mismatch | 5 |
| protocol violation (schema, size, type) | 5 |
| abusive | 6 |
| injection | 8 |
| replay / bad sequence / tampered key or media signature | 10 |

Default thresholds (install-wide):
- ≥ 10: warning text in the widget.
- ≥ 20: throttled to 1 message / 30 s and forced re-verify.
- ≥ 35: temporary ban; escalates 1 h → 24 h → 7 days on repeat offences.
- 3 temporary bans within 30 days: flagged for a permanent ban; an admin
  confirms it **[call]**. Until confirmed, the 7-day ban applies. This protects
  shared addresses (office NAT, mobile CGNAT) from automatic permanent bans.

Address handling **[call]**:
- IPv4 scored and banned per address; IPv6 per /64.
- **Exempt list** (dashboard-managed IPs/CIDRs, e.g. the office network): no
  scoring or bans, still rate-limited at a relaxed rate and still logged.

Bans are recorded in Postgres (durable, with reason and evidence links to
request-log rows) and mirrored in Redis; the mirror is rebuilt at startup.
Admins can ban/unban IPs or CIDRs manually.

Rate limits (defaults): per IP 20 messages / 10 min, 5 challenges / 10 min;
per bot global messages per minute; per bot daily spend cap — once reached
the bot shows its "unavailable" message until the next day (UTC).

## 10. Knowledge

### 10.1 Sources
Per bot, added from the dashboard:
- **Web:** single URL, or crawl from a start URL limited to the same host, with
  max depth and max pages; optional sitemap; respects robots.txt **[call]**;
  blocks private/internal addresses; optional re-crawl schedule. Our own
  crawler fetches pages; Docling converts the HTML.
- **Files:** PDF (text or scanned), DOCX, PPTX, XLSX, CSV, TXT, MD, HTML,
  PNG/JPG/WEBP/TIFF. Upload cap 25 MB per file **[call]**.

### 10.2 Conversion and OCR (worker)
Docling, in-process, with RapidOCR on CPU; full-page OCR for scanned PDFs and
images. Keeps headings, page numbers, tables (as structured text), and sheet
names. CSV/XLSX rows become `Column: value; …` text with table/sheet name.
Models are downloaded at image build time; the worker runs offline.

### 10.3 Figures and images
Every figure in a document, and every uploaded image, is saved as a
knowledge image with: caption (if any), OCR text, source, page and position,
and links to the chunks next to it. Images are retrieved through their
linked chunks, and their OCR text is searchable.

### 10.4 Sensitivity screening and approval
Every chunk and every image's OCR text is screened at ingestion with the same
rules as §8.4 step 4, plus an optional cheap-model pass **[call: on by
default]**. Each item gets a state:
- `approved` — usable by the bot.
- `held` — flagged; invisible to the bot until an admin approves it in the
  dashboard (with the reason shown).
- `excluded` — admin removed it.

Images start `held` by default **[call]**, because screenshots and diagrams
often show things text screening misses (internal URLs, consoles, configs). An
admin approves them in bulk or one by one.

### 10.5 Chunking and embeddings
Docling's hybrid chunker, token-aware with the embedding model's tokenizer,
keeping headings and captions as context. Embeddings via Pydantic AI's
`Embedder` with a local `sentence-transformers` model, `bge-small-en-v1.5`
(384 dimensions, MIT) **[call]** — no provider cost, works offline, English.
The same model runs in `api-public` for query embedding and in the grounding
check. Changing the model triggers re-embedding.

### 10.6 Retrieval
Postgres hybrid search: pgvector cosine similarity + Postgres full-text
search, merged with reciprocal rank fusion, filtered to the bot and to
`approved` items; top k = 6 **[call]**.

### 10.7 Ingestion flow
Async job in the worker with dashboard status: queued → converting → OCR →
screening → embedding → ready / needs review / failed (with reason). Re-ingest
and delete per source. After ingestion the worker refreshes the bot's
knowledge topic summary (included in the answer call). Worker has CPU-thread and
memory limits so large scanned PDFs don't starve the API.

## 11. Models and providers (Pydantic AI)

- Providers configured in the dashboard: OpenAI, Anthropic, Google, Groq,
  Mistral, OpenRouter, Bedrock, plus Ollama/vLLM and any other
  OpenAI-compatible endpoint. Credentials stored encrypted in Postgres with a
  master key from the environment (`APP_MASTER_KEY`).
- A `ModelFactory` class turns a bot's stored config into a Pydantic AI model
  object using the **native** model class: `OpenAIResponsesModel` (Responses
  API), `AnthropicModel` (Messages API), `GoogleModel`, etc. The generic
  OpenAI-compatible class is used only for providers with no native API in
  Pydantic AI (e.g. Ollama, vLLM, custom endpoints).
- Only function tools and `ToolOutput` are used, so behaviour is the same on
  every provider (provider-only built-in tools are avoided).
- Optional fallback model per bot via `FallbackModel`; SDK-level retries set to
  0 when a fallback is configured.
- A model price table (per 1M input/output tokens) in the dashboard feeds
  spend tracking and caps, cross-checked with `RunUsage`.
- Provider failure → "unavailable" message, no score.
- Optional OpenTelemetry tracing (content excluded) to any OTLP backend;
  Logfire not required.
- Pydantic AI is pinned to an exact v2 version; upgrades go through CI.

## 12. Dashboard

### 12.1 Access
- **Private by default:** the dashboard container publishes its port on
  `127.0.0.1` (set `DASHBOARD_BIND` to a LAN IP to reach it on the home
  network). The tunnel doesn't route it.
- **Optional public:** documented tunnel hostname protected by Cloudflare
  Access; the admin API also verifies `Cf-Access-Jwt-Assertion` when
  `CF_ACCESS_*` settings are set.
- Always: local admin accounts (argon2 hashes), HttpOnly SameSite cookie
  sessions, CSRF protection, login rate limiting, TOTP second factor
  **[call]**. First admin from env on first start
  (`ADMIN_BOOTSTRAP_EMAIL` / `ADMIN_BOOTSTRAP_PASSWORD`) or a CLI command.

### 12.2 Pages
- **Overview:** requests over time by label, verifications, blocks, deflections,
  spend today vs cap, per bot.
- **Bots:** everything in §6; live widget preview; copyable loader snippet.
- **Knowledge:** sources, upload, crawl settings, ingestion status, chunk and
  image browser, **review queue** for held items (approve/exclude, bulk),
  test-a-question box showing which passages and images are retrieved.
- **Requests:** searchable log — time, bot, IP, country (`CF-IPCountry`),
  session, message, label, language, score change, searches made, retrieved
  and cited passages, images shown, check result (passed / judged: verdict),
  answer, model, tokens, cost, latency, outcome.
- **Bans:** active and past bans, permanent-ban review flags, score history per
  IP, exempt list, manual IP/CIDR ban, unban.
- **Model playground** (§12.3) and **Cost analysis** (§12.4).
- **Providers & pricing**, **Settings** (chat domain, Turnstile keys,
  retention, signing-key rotation, ban thresholds, default limits),
  **Admins**.

### 12.3 Model playground
- Pick a bot, type a question (or a short multi-turn conversation), and run
  it through the real pipeline in test mode. The gateway checks (Turnstile,
  session, scoring) are skipped, since the admin is already signed in.
- Optional model override per stage (answer call, judge) without
  changing the bot's saved config.
- Result view: final reply and images; label and language; every search the
  agent made (query, passages returned, scores); cited passages; grounding
  check result and judge verdict; and per stage the model, input / output /
  cache tokens, model requests, tool calls, latency, and cost, with totals.
- **Compare:** run the same question on up to 4 model setups side by side
  (answer, tokens, latency, cost).
- **Test sets:** saved lists of questions, each with the expected outcome
  (`answered`, `not_in_knowledge`, `deflected`, `refused`, `pleasantry`) and
  optional must-mention / must-not-mention phrases. Run a whole set against
  a bot or a model setup to get pass/fail per question plus total and average
  tokens and cost, so model or prompt changes can be checked before going
  live. Past runs are kept for comparison.
- Test spend is tracked separately from visitor spend, with its own daily cap
  **[call]**, and never counts toward a bot's visitor cap.

### 12.4 Cost analysis
- **Actual spend:** by bot, day, stage, model, and outcome (answered,
  refused, deflected, blocked). Cost per answered message; share of spend on
  refusals and abuse; spend vs daily cap; top costly sessions.
- **Calculator:** estimate daily and monthly cost from:
  - expected conversations per day and messages per conversation,
  - outcome mix (% answered / refused / pleasantry / blocked before any model
    call),
  - the model chosen for each stage,
  - per-stage token averages, taken from real traffic when there is enough of
    it, otherwise from playground and test-set runs, otherwise typed in.
  Outputs: cost per message, per conversation, per day and per month; a
  per-stage breakdown; a comparison table across candidate model setups;
  and how many conversations a day the current spend cap allows.
- Prices come from the editable price table (per 1M input, output, and cached
  tokens). It is pre-filled from the pricing data Pydantic AI uses for its
  cost figures where available **[call: builder confirms the source]**, and
  every price can be overridden.

## 13. Data model (outline)

Postgres:
- `admins`, `admin_sessions`
- `providers` (encrypted credentials), `model_prices`
- `bots` (config columns + JSON for look/limits/scoring/sales), `bot_media`
- `knowledge_sources` (type, origin, status, error)
- `knowledge_chunks` (text, location, state, screen reasons, `tsvector`,
  `vector(384)`)
- `knowledge_images` (file path, caption, OCR text, location, state, screen
  reasons), `chunk_images` (links)
- `bot_topic_summaries`
- `requests` (one row per chat message and per security event)
- `stage_usage` (one row per pipeline stage: request or test run, stage,
  provider, model, tokens, requests, tool calls, cost, latency)
- `test_sets`, `test_cases`, `test_runs`, `test_run_results`
- `bans`, `ip_exemptions`
- `settings`, `signing_keys` (encrypted)

Redis (all with TTLs except where noted):
- `challenge:{id}`, `session:{sid}`, `session:{sid}:seq`, `session:{sid}:hist`
- `score:{ip_hash}`, `rate:{kind}:{ip_hash|bot}:{window}`
- `spend:{bot}:{yyyymmdd}`
- `ban:{ip_hash}`, `exempt` (mirrors; rebuilt at boot)
- job queue keys

## 14. Privacy and retention
- Request-log rows deleted after `RETENTION_DAYS` (default 30) by the worker;
  ban evidence is kept while the ban is active.
- Widget shows the bot's privacy notice under the input.
- Redis never stores raw IPs. No visitor names or emails are collected.

## 15. Deployment and releases

### 15.1 Images (GHCR)
- `ghcr.io/morpheuslord/simple-chat-bot-api` — FastAPI app (roles `public`,
  `admin`, `migrate`), widget and loader assets, local embedding model, CPU
  torch.
- `ghcr.io/morpheuslord/simple-chat-bot-worker` — ingestion: Docling,
  RapidOCR, models baked in, offline.
- `ghcr.io/morpheuslord/simple-chat-bot-dashboard` — nginx serving the React
  build, proxying `/api` to `api-admin`.
- All multi-arch (`amd64`, `arm64`), non-root, with healthchecks.

### 15.2 GitHub Actions
- On pull request and push to `main`: lint, type-check, tests (Python and
  TypeScript), image builds for both architectures without push.
- On tag `vX.Y.Z`: build and push all images tagged `X.Y.Z`, `X.Y`, `latest`;
  create a GitHub Release with notes and the compose file attached.
- `edge` tag from `main` **[call]** for testing before a release.

### 15.3 Compose stack
`deploy/compose.yaml` + `deploy/.env.example`, services: `migrate` (one-shot),
`api-public`, `api-admin`, `worker`, `dashboard`, `postgres` (pgvector image,
named volume), `redis`, `cloudflared` (token-based named tunnel), and a shared
`media` volume. Only `dashboard` publishes a host port (per `DASHBOARD_BIND`).
A compose tool points at this compose file and pulls images; no source
checkout or build on the host.

### 15.4 Tunnel
Named tunnel on the owner's domain; ingress maps `chat.<domain>` →
`http://api-public:8080` and nothing else. README documents optional
Cloudflare WAF rules (block datacenter ASNs, country rules) and optional
dashboard exposure behind Cloudflare Access.

## 16. Repository layout (proposed)
```
api/          Python package (public, admin, pipeline, agents), tests, Dockerfile
worker/       Ingestion package, tests, Dockerfile (shares models with api/)
widget/       TypeScript loader + embed widget (built into api image)
dashboard/    React + TypeScript dashboard, Dockerfile
deploy/       compose.yaml, .env.example, cloudflared example config
docs/         design and operator docs
.github/workflows/
```
Shared Pydantic models and database code live in one Python package used by
both `api` and `worker` **[call]**.

## 17. Testing
Every area covers good, bad, expected-error, unexpected, absurd, and hostile
inputs. Real model calls are blocked in tests (`ALLOW_MODEL_REQUESTS = False`);
agents run against Pydantic AI's `TestModel`/`FunctionModel`, embeddings
against `TestEmbeddingModel` or the real local model where similarity matters.
- **Protocol/security (integration, real Postgres + Redis):** missing/forged
  `CF-Connecting-IP`, wrong `Sec-Fetch-*`, disallowed referer, expired/forged
  embed ticket, challenge reuse, Turnstile token with wrong cdata/action/host,
  session key tampering, wrong IP/UA, seq replay and gaps, parallel requests
  with same seq, oversized/malformed bodies, unicode tricks (zero-width,
  homoglyphs, RTL), forged/expired media signatures, ban escalation, decay,
  exemptions, IPv6 /64 grouping, spend cap reached, disabled/unknown bot.
- **Pipeline:** every reply label routed correctly and non-`answered` model
  text discarded; exactly one model call per message on the normal path;
  thinking disabled per provider; reply cites passages it was never given
  (refusal, no retry by default); grounded answers pass the cheap check;
  answers citing real passages but adding facts or numbers are flagged and
  judged; secret-like strings and restricted topics deflected; non-English
  answers judged; pleasantries never call a model; usage/cost limits hit.
- **Ingestion:** every file type; scanned PDF; image-only uploads; empty,
  corrupt, huge, password-protected, and zip-bomb-like files; crawl limits,
  off-host and private-address links; sensitive chunks and images held.
- **Dashboard:** auth, CSRF, TOTP, review queue, Playwright for key flows;
  widget e2e on an allowed and a disallowed test page.

## 18. Left to the builder
- Specific libraries beyond those named (ORM/migrations, job queue, HTTP
  client, crawler, UI component kit, charting), within the stack in §4.
- Exact prompts for the answer call and the judge, within §8.
- Thresholds for the grounding check, tuned against test cases.
- Exact dashboard layouts and widget visual design within the look options.
- Default numeric values marked as defaults.
