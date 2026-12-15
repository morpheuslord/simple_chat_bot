# Admin API (dashboard contract)

The REST API the React dashboard calls. Served by `scb-api serve admin` (port 8081).
The dashboard's nginx proxies `/api/` to it, so the browser sees one origin and all
paths below are relative to `/api/v1`. Everything is JSON unless stated.
Binding names come from the build contract; this file is the contract for the UI.

## 1. Conventions

**Auth on every route.** Every route needs a signed-in admin, except
`POST /auth/login`, the three TOTP steps `setup`, `verify` and `skip` (they need the short-lived pending cookie from
login), and `GET /healthz`. `/healthz` is the container healthcheck. It sits at the root of the
admin app, **not** under `/api/v1`, returns `{"status":"ok"}`, and is never proxied by the
dashboard's nginx (nginx has its own `/healthz`). Cloudflare Access checks skip it too.

**Access.** Every signed-in route also belongs to one dashboard **area** and needs a
**level** there: reads (`GET`) need `view`, changes need `edit`. The caller's role
decides what they have (see section 9 and [Users and access](dashboard/admins.md)).
Missing access is `403 forbidden` with a message such as
`"Your account cannot change bots."`. `GET /auth/me` returns the caller's role and
full access map, so the UI can hide what the user cannot use. The caller's own
account routes (`/auth/me`, `/auth/logout`, `/auth/password`, `/auth/totp/enrol`,
`/auth/totp/enrol/confirm`, `/auth/totp/disable`) need no area. CSRF is
checked before access, so a request without the token is `csrf_failed` either way.

**Cookies.** Secure transport (request is https per `X-Forwarded-Proto`, or arrives via
Cloudflare Access, or the host is `localhost`/`127.0.0.1`/`[::1]`): names carry the
`__Host-` prefix and the cookies are `Secure; Path=/`. Plain http on another host (a LAN
bind): the prefix and `Secure` are dropped, because browsers would reject them, and the
server logs a warning once. Every login and `/auth/me` response has
`insecure_transport: boolean`; show a banner when it is `true`.

| Cookie (secure / plain-http name) | Flags | Purpose |
|---|---|---|
| `__Host-scb_pending` / `scb_pending` | HttpOnly, SameSite=Strict, 5 min | after password step, before TOTP |
| `__Host-scb_session` / `scb_session` | HttpOnly, SameSite=Strict, 12 h absolute, 30 min idle | the signed-in session |
| `__Host-scb_csrf` / `scb_csrf` | SameSite=Strict, readable by JS | CSRF token (also returned in JSON) |

The CSRF token is also in the JSON of `POST /auth/login`, `POST /auth/totp/verify` and
`GET /auth/me` (`csrf_token`); read it from the cookie or from there, and send it as the
header. The cost calculator is computed server-side (`POST /cost/calculator`).

**CSRF (double submit).** Every `POST`, `PUT`, `PATCH`, `DELETE` must send header
`X-CSRF-Token: <value of the __Host-scb_csrf cookie>`. The server checks the header
equals the cookie and is the token bound to the session. If an `Origin` header is
present it must name the request's host and port (`Host` or `X-Forwarded-Host`; nginx
forwards the browser's `Host` with its port). `Origin: null` or no `Origin` is not a
failure on its own; the token decides. A `Sec-Fetch-Site` other than `same-origin` or
`none` is refused. Missing or wrong token, or a foreign origin: `403 csrf_failed`. The
SPA is served with `Referrer-Policy: same-origin` so its requests carry a real `Origin`.
`POST /auth/login` is the only exempt call (no session exists yet; SameSite=Strict covers it). The TOTP calls need the header (the login response carries the token).
Use `credentials: "same-origin"` on every `fetch`.

**Caller address.** Login throttling and audit rows use the caller's IP. The direct peer
is the dashboard's nginx, so the API reads `X-Forwarded-For` (nginx sets it to
`$remote_addr`, replacing anything the client sent) and, when `CF_ACCESS_*` is set,
prefers `Cf-Connecting-IP`. Those headers are honoured only when the peer is in
`ADMIN_TRUSTED_PROXIES` (comma-separated networks; default loopback and private ranges:
`127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, ::1/128, fc00::/7`; empty
trusts nothing). From any other peer they are ignored and the peer address is used.

**Error envelope** (every non-2xx):

```ts
type ApiError = {
  error: {
    code: string;          // machine code, see table
    message: string;       // safe to show
    fields?: { path: string; message: string }[]; // validation errors only
  };
  request_id: string;
};
```

| Status | `code` |
|---|---|
| 400 | `bad_request` |
| 401 | `unauthenticated`, `invalid_credentials`, `invalid_code`, `session_expired` |
| 403 | `csrf_failed`, `forbidden` (the role does not reach this area or user), `access_denied` (Cloudflare Access) |
| 404 | `not_found` |
| 409 | `conflict` (duplicate, last active owner, changing yourself, in use) |
| 413 | `payload_too_large` |
| 415 | `unsupported_media_type` (extension or content does not match) |
| 422 | `validation_error` (with `fields`) |
| 429 | `rate_limited` (`Retry-After` header), `test_cap_reached` |
| 502 | `provider_error` |
| 503 | `unavailable` |

Unknown fields in any request body are rejected with `422`. Path ids must be UUIDs
(bad UUID: `422`); unknown id: `404`.

**Pagination.** List endpoints that can be large take `?limit=` (1-200, default 50)
and `?cursor=` (opaque) and return:

```ts
type Page<T> = { items: T[]; next_cursor: string | null };
```

Small lists (bots, providers, prices, users) return the same shape with
`next_cursor: null`. Times are ISO-8601 UTC strings. Money is a decimal string
(`"0.001234"`), tokens are integers.

**Audit.** Every state-changing admin call writes a `requests` row with
`kind="security"`, `event="admin.<area>.<action>"` and `details` (admin id, target id,
changed field names, never values of secrets). Read them with
`GET /requests?kind=security&event_prefix=admin.`.

Shared types used below:

```ts
type UUID = string;
type ReplyLabel = "pleasantry"|"answered"|"not_in_knowledge"|"off_topic"|
                  "sensitive"|"injection"|"abusive"|"unavailable";
type ModelRef = { provider_id: UUID; model_name: string };
type StageName = "answer" | "judge" | "embed_query";
type ProviderKind = "openai"|"anthropic"|"google"|"groq"|"mistral"|"openrouter"|
                    "bedrock"|"ollama"|"openai_compatible";
```

## 2. Auth

```ts
type Role = "owner" | "editor" | "viewer" | "custom";
type Area = "bots" | "knowledge" | "requests" | "bans" | "playground" | "cost" |
            "providers" | "settings" | "users";
type Level = "none" | "view" | "edit";
type Admin = { id: UUID; email: string; is_active: boolean;
               role: Role;
               permissions: Record<Area, Level>;   // effective access, every area present
               totp_enrolled: boolean;
               totp_required: boolean;   // this user's own flag (set on /admins)
               totp_enforced: boolean;   // own flag OR the install-wide require_totp setting
               created_at: string };
```

### `POST /auth/login`
Body `{ email: string; password: string }`. Rate limited (5 failures per email+IP and 20
per IP, per 15 min; then `429` with `Retry-After`). Wrong password, unknown email and
disabled account all return the same `401 invalid_credentials` after the same work.
Success sets the pending and CSRF cookies:

```ts
type LoginResponse = { status: "totp_required" | "totp_setup_required" | "totp_setup_offered";
                       csrf_token: string; insecure_transport: boolean };
```

`totp_required`: the admin has two-factor; send a code. `totp_setup_required`: no
two-factor yet and it is required (the user's `totp_required`, or the `require_totp`
setting); set it up. `totp_setup_offered`: no two-factor and not required; set it up or
call `/auth/totp/skip`.

### `POST /auth/totp/verify`
Needs the pending cookie. Body `{ code: string }` (6 digits). If the admin has a TOTP
secret, the code is checked against it (window of one step either side; a code is
accepted once, a replay gives `401 invalid_code`). If not (`totp_setup_required`), the
code is checked against the secret from `/auth/totp/setup` and, if right, stored sealed.
Five wrong codes burn the pending login. Wrong codes are also counted per admin, across
logins: a correct password does not reset that count, only a correct code does. The
attempt after five wrong codes locks this step and `/auth/totp/setup` for the admin with
`429 rate_limited` (`Retry-After`), even for a right code: 15 min, doubling on each new
lock up to 24 h; the history is forgotten 48 h after the last lock. Failures and locks
are audited (`admin.auth.totp_failed`, `admin.auth.totp_locked`). Success sets the session
cookie, rotates the CSRF cookie, clears pending:

```ts
type SessionResponse = { admin: Admin; csrf_token: string; insecure_transport: boolean;
                         recovery_codes_left: number };   // 0 when none were made
```

The `code` field also takes a two-factor recovery code (such as `k7m2-9xqp`) in place of
the 6-digit code. Each recovery code works once. Using one is audited as
`admin.auth.recovery_code_used` with the number left.

### `POST /auth/totp/setup`
Needs the pending cookie of an admin with no TOTP yet (else `409`; `429` while the
admin's two-factor step is locked). Returns the secret
once; scan the URI as a QR code:

```ts
type TotpSetup = { secret: string; otpauth_uri: string };
```

### `POST /auth/totp/skip` -> `SessionResponse`
Needs the pending cookie and CSRF token. Finishes the login without two-factor. The
server checks again at this moment: an admin with two-factor, or one for whom it is
required (own flag or `require_totp`), gets `403 totp_required` and keeps the pending
login (setup still works). Success drops the pending login, so a replay gets `401`.
Audited as `admin.auth.totp_skipped` then `admin.auth.login`; refusals as
`admin.auth.totp_skip_refused`.

### `GET /auth/me` -> `SessionResponse`
Also how the UI restores state on reload. `401 unauthenticated` when signed out.

### `POST /auth/logout` -> `204`
Deletes the server session and clears cookies.

### `POST /auth/password` -> `204`
Body `{ current_password: string; new_password: string }` (12-256 chars). Ends all other
sessions of this admin.

### `POST /auth/totp/enrol` -> `TotpSetup`
Signed in, CSRF token. Starts two-factor setup for the caller: a new secret, held for 5
minutes against this session only. `409` when two-factor is already set up; `429` while
the admin's two-factor step is locked.

### `POST /auth/totp/enrol/confirm` -> `SessionResponse`
Body `{ code }`. Checks the code against the secret from `/auth/totp/enrol` and stores
it sealed. `400` when setup was not started (or expired, or started in another session),
`401 invalid_code` for a wrong code (the session stays valid), `409` when already set
up. Wrong codes count against the same per-admin lockout as the login code. Ends the
caller's other sessions. Audited as `admin.auth.totp_enrolled`.

### `POST /auth/totp/disable` -> `SessionResponse`
Body `{ code }`: a current code. Turns the caller's two-factor off. `409` when it is not
set up; `403 totp_required` when it is required for the caller (checked before the
code); `401 invalid_code` for a wrong or reused code. Ends the caller's other sessions.
Audited as `admin.auth.totp_disabled` (refusals `admin.auth.totp_disable_refused`).

### `POST /auth/totp/recovery-codes` -> `{ codes: string[] }`
Body `{ code }`: a current 6-digit code. Makes 10 new recovery codes and returns them
once. The old set stops working at once. `409` when two-factor is not set up, `401
invalid_code` for a wrong code. Audited as `admin.auth.recovery_codes_new`.

### Sessions

Any signed-in user, own sessions only.

```ts
type AdminSession = { id: UUID; current: boolean;
                      device: string;            // "Firefox on Linux", "Unknown browser"
                      ip: string | null; user_agent: string | null;
                      route: "console" | "local";
                      created_at: string; last_seen_at: string; expires_at: string };
```

- `GET /auth/sessions` -> `{ items: AdminSession[]; idle_timeout_s: number;
  absolute_timeout_s: number }`. A session ends after `idle_timeout_s` (30 min) without
  a request, or `absolute_timeout_s` (12 h) after sign-in.
- `DELETE /auth/sessions/{id}` -> `204`. Revoking the current session signs you out and
  clears the cookies. Audited as `admin.auth.session_revoked`.
- `POST /auth/sessions/revoke-others` -> `{ revoked: number }`. Ends every other session
  of the caller. Audited as `admin.auth.sessions_revoked`.

## 3. Bots

```ts
type CtaLink = { label: string; url: string };
type BotConfig = {
  persona: string; purpose: string; instructions: string;
  restricted_topics: string[]; restricted_patterns: string[];
  look: {
    title: string; logo_media_id: UUID | null;
    bubble_icon_media_id: UUID | null;      // image on the closed bubble; widget default when null
    bubble_position: "bottom-right" | "bottom-left";
    colors: { accent: string; background: string; text: string };
    greeting: string; placeholder: string; privacy_notice: string;
    theme: "light" | "dark" | "auto";
  };
  limits: { max_message_chars: number; messages_per_session: number;
            bot_messages_per_minute: number; daily_spend_cap_usd: string;
            history_turns: number; max_output_tokens: number; answer_timeout_s: number };
  sales: { cta_links: CtaLink[]; contact: string };
  models: { answer: ModelRef; judge: ModelRef; fallback: ModelRef | null } | null;
  messages: { greeting: string; refusal: string; deflection: string;
              not_in_knowledge: string; unavailable: string;
              pleasantry_replies: Record<string, string> };
  score_weights: Record<string, number>;
  extra_injection_patterns: string[];
};
type Bot = { id: UUID; public_id: string; name: string; enabled: boolean;
             allowed_origins: string[]; config: BotConfig };
```

Origins are exact `https://host[:port]` or `https://*.example.com`, plus `http://localhost[:port]` for
development (accepted and stored, but only honoured when `ENVIRONMENT` is not `production`). Other plain-http origins are rejected. Colors are `#rrggbb`. The config is the platform `BotConfig`; its limits apply (CTA links must be
`https://` or `mailto:`, spend cap has two decimals, regex lists must compile, instructions max
8000 chars). Violations come back as `422` with `fields`.

| Method | Path | Notes |
|---|---|---|
| GET | `/bots` | `Page<Bot>` |
| POST | `/bots` | body `{ name; allowed_origins; config? }` (config defaults filled in) -> `201 Bot` |
| GET | `/bots/{id}` | `Bot` |
| PATCH | `/bots/{id}` | body `{ name?; enabled?; allowed_origins?; config?: Partial<BotConfig> }`; each config section sent (`look`, `limits`, `sales`, `models`, `messages`, ...) replaces that section whole; `models` may be `null`. Model refs must point at an existing provider, and every model (`answer`, `judge`, `fallback`) must be able to run with thinking off (`ModelFactory.describe`); otherwise `422` with `fields` such as `config.models.answer: not single-pass capable`. A provider that is merely disabled is accepted. -> `Bot` |
| GET | `/bots/{id}/embed` | `{ public_id; loader_snippet; iframe_snippet; embed_url }` |
| GET | `/bots/{id}/cache` | Answer-cache counts for the bot's current cache: `{ enabled; entries; hits; misses; hit_rate: number\|null; last_cleared_at: datetime\|null; ttl_hours; max_entries; top: { question; hits; created_at }[] }` (`top` is the 20 most-served entries). `404` for an unknown bot, `503` when Redis can't be reached. Area `bots`, view. |
| POST | `/bots/{id}/cache/clear` | Starts a fresh cache (new generation) and resets hits and misses. Audited as `bot.cache_clear`. -> the new stats. Area `bots`, edit. |
| POST | `/bots/{id}/media` | multipart: `kind` (`logo`\|`bubble_icon`) + `file` (PNG/JPEG/WEBP, max 1 MB) -> `201 { media_id; url }`; then PATCH `look.logo_media_id` or `look.bubble_icon_media_id`. Visitors fetch them, unsigned, from the public routes `/media/{public_id}/logo` and `/media/{public_id}/bubble-icon`. |
| GET | `/media/{media_id}` | image bytes for dashboard preview (`nosniff`, no SVG ever) |

Bots are disabled, not deleted, in v1.

## 4. Knowledge

```ts
type SourceStatus = "queued"|"converting"|"ocr"|"screening"|"embedding"|
                    "ready"|"needs_review"|"failed";
type Source = {
  id: UUID; bot_id: UUID; kind: "url"|"crawl"|"file"; origin: string;
  filename: string | null;
  settings: { max_depth?: number; max_pages?: number; use_sitemap?: boolean;
              recrawl_every_hours?: number | null };
  status: SourceStatus; error: string | null; last_ingested_at: string | null;
  counts: { chunks: number; held: number; excluded: number; images: number };
  created_at: string;
};
```

| Method | Path | Notes |
|---|---|---|
| GET | `/bots/{id}/sources` | `Page<Source>` with live status |
| POST | `/bots/{id}/sources/files` | multipart, field `files` (1-10 files). Each file at most 1 GB, and all files in one request together at most 1 GB (the dashboard sends one file per request); allowed: PDF, DOCX, PPTX, XLSX, CSV, TXT, MD, HTML, PNG, JPG, WEBP, TIFF. Type is checked by extension **and** file signature. Each file is written under `MEDIA_DIR` and recorded as a `media` row of kind `source_file` (migration `0002`); the source's `settings.media_id` names it, and that is the only way the worker finds an upload. The source is then queued with `IngestionQueue.enqueue_source`. -> `202 { items: Source[] }` |
| POST | `/bots/{id}/sources/urls` | `{ url; crawl?: { max_depth (0-5); max_pages (1-500); use_sitemap; recrawl_every_hours } }`; no `crawl` = single page. http/https only; private addresses are refused by the worker (source fails with a reason). -> `202 Source` |
| GET | `/sources/{id}` | `Source` |
| POST | `/sources/{id}/reingest` | `202 Source`. `IngestionQueue.enqueue_source` sets the status back to `queued` and queues the job once, however often it is called (`404` for an unknown source) |
| DELETE | `/sources/{id}` | deletes chunks, images and the stored upload (`source_file` media row and file) too -> `204` |

### Chunk and image browser, review queue

```ts
type ItemState = "approved" | "held" | "excluded";
type Chunk = { id: UUID; source_id: UUID; ordinal: number; text: string; headings: string[];
               location: Record<string, unknown>; state: ItemState; screen_reasons: string[];
               image_ids: UUID[] };
type KImage = { id: UUID; source_id: UUID; url: string; caption: string | null;
                ocr_text: string | null; location: Record<string, unknown>;
                state: ItemState; screen_reasons: string[] };
```

| Method | Path | Notes |
|---|---|---|
| GET | `/bots/{id}/chunks` | filters `state`, `source_id`, `q` (text contains); `Page<Chunk>` |
| GET | `/bots/{id}/images` | filters `state`, `source_id`; `Page<KImage>` |
| GET | `/images/{image_id}/file` | image bytes (admin preview) |
| GET | `/bots/{id}/review` | held items, oldest first: `Page<{ type: "chunk"\|"image"; item: Chunk \| KImage }>`; `?type=` filter |
| POST | `/bots/{id}/review/decisions` | `{ items: { type: "chunk"\|"image"; id: UUID }[] (1-500); action: "approve"\|"exclude" }` -> `{ updated: number; missing: UUID[] }`. When anything changed, the bot's topic summary is rebuilt (`scb_core.knowledge.topics.TopicSummaryStore`). Sources whose held items are all resolved settle to `ready`. |
| PATCH | `/chunks/{id}` , `/images/{id}` | `{ state: ItemState }` (also lets an admin re-include an excluded item). Rebuilds the bot's topic summary |
| POST | `/bots/{id}/retrieval-preview` | test-a-question; `{ question (1-500); top_k? (1-20, default 6) }` -> `{ passages: { chunk: Chunk; score: number; rank_vector: number\|null; rank_text: number\|null; via: "search"\|"section"\|"entity"\|"link"; matched: string[]; section: string; context_before: string; context_after: string }[]; images: KImage[] }`. It calls the bot's own retriever (`KnowledgeRetriever`, the one the answer pipeline uses): hybrid search, approved items only. `rank_vector` and `rank_text` are the passage's places (from 1) in the two lists before fusion, `null` when it was not in that list (always for passages the knowledge graph added). `via` says why the passage is there (`section`: a search hit widened to its heading section; `entity` or `link`: added by the [knowledge graph](knowledge/ontology.md), with the names or anchor text in `matched`), and `section` or `context_before`/`context_after` is the extra text the answer model gets with it. No model is called. |

## 5. Requests log

```ts
type RequestRow = {
  id: number; at: string; bot_id: UUID | null; bot_name: string | null;
  session_id: string | null; ip: string | null; ip_hash: string; country: string | null;
  kind: "chat" | "security"; label: ReplyLabel | null; event: string | null;
  message: string | null; reply: string | null;
  outcome: string;   // chat rows: "answered" (a reply was sent; see label). security rows: the public
                     // error code, e.g. reverify, slow_down, blocked, unavailable, bad_request
  score_delta: number;
  details: Record<string, unknown>;          // small, safe facts: request_id, reason, method, path, seq ...
  usage: StageUsage[];                       // empty in list view; filled in detail view
  totals: { input_tokens: number; output_tokens: number; cost_usd: string; latency_ms: number };
};
// provider_kind is "none" when the stage ended without any model (guard paths such as
// pleasantries and rule-based refusals) and "local" for the on-box query embedding.
type StageUsage = { stage: StageName; provider_kind: ProviderKind | "none" | "local"; model_name: string;
  input_tokens: number; output_tokens: number; cache_read_tokens: number;
  cache_write_tokens: number; model_requests: number; tool_calls: number;
  cost_usd: string; latency_ms: number; is_test: boolean };
```

- `GET /requests` filters: `bot_id`, `kind`, `label`, `event`, `event_prefix`, `outcome`,
  `ip` (exact), `ip_hash`, `session_id`, `country`, `q` (substring of message/reply),
  `from`, `to`, `min_score_delta`. Newest first. `Page<RequestRow>`.
- `GET /requests/{id}` -> `RequestRow` with `usage` filled.

## 6. Bans, exemptions, permanent review

```ts
type Ban = { id: UUID; network: string; ip_hash: string | null; scope: "install"|"bot";
  bot_id: UUID | null; kind: "temporary"|"manual"|"permanent"; reason: string;
  starts_at: string; ends_at: string | null; created_by: UUID | null;
  flagged_for_permanent: boolean; evidence_request_ids: number[]; lifted_at: string | null;
  active: boolean;
  reference: string;               // "B-" + 8 hex, upper case; the code the visitor sees
  signals: BanSignal[];            // the evidence when it was imposed (empty for manual bans)
  hard_points: number; soft_points: number; medium_events: number;   // summed from signals
  false_positive: boolean;         // lifted as a mistake; left out of escalation
  lift_note: string | null };
type BanSignal = { event: string; strength: "soft"|"medium"|"hard"; points: number; at: string };
type ScoreState = "clear"|"warning"|"throttled"|"ban";
type Exemption = { id: UUID; network: string; note: string; created_by: UUID | null;
                   created_at: string };
```

| Method | Path | Notes |
|---|---|---|
| GET | `/bans` | `status=active\|past\|all` (default active), `scope`, `bot_id`; `Page<Ban>` |
| POST | `/bans` | manual ban `{ network (IP or CIDR); scope?: "install"; bot_id?; reason; duration_hours?: number \| null (null = until lifted) }` -> `201 Ban`. `422` for networks wider than /16 (v4) or /48 (v6), or when `scope` and `bot_id` disagree (a bot ban needs `bot_id`; an install ban must not have one). Goes through the gateway ban service, so it applies on the next visitor request. |
| POST | `/bans/{id}/lift` | optional body `{ mistake?: boolean (default false); note?: string \| null (max 500) }` -> `Ban`. No body is a plain lift: the ban ends and the address's score is cleared. With `mistake: true` the ban is also marked `false_positive` (out of escalation and the permanent flag, flag cleared), `note` is kept as `lift_note`, and the address's score, signals and forced re-verify are cleared. Audited as `ban.lift` |
| GET | `/bans/permanent-review` | bans with `flagged_for_permanent` and not yet confirmed: `Page<Ban>` |
| POST | `/bans/{id}/confirm-permanent` | `Ban` (kind becomes `permanent`) |
| POST | `/bans/{id}/dismiss-flag` | `Ban` |
| GET | `/scores/{ip_hash}` | why an address stands where it does: `{ ip_hash; current_score: number; score: number (same value); state: ScoreState; hard_points: number; medium_events: number; good_replies: number; trusted: boolean; signals: BanSignal[]; events: RequestRow[] }`. `current_score` is the gateway's live decayed score; `state` shows `throttled` when the score is past the ban threshold without enough evidence; `hard_points` and `medium_events` count inside the evidence window; `good_replies` are normal answers in the last 24 hours; `events` are the stored security events, newest 200 |
| GET | `/exemptions` | `Page<Exemption>` |
| POST | `/exemptions` | `{ network; note }` -> `201 Exemption` (`409` if present, `422` for networks wider than /16 or /48) |
| DELETE | `/exemptions/{id}` | `204` |

## 7. Providers and prices

Credentials are **write-only**. They are sealed before they reach Postgres and are never
returned, logged, or echoed in errors. The admin API seals them with core's single
`ProviderCredentialSealer` (JSON bound to the provider row id), the same class the model layer
uses to open them, so the field names above are exactly what `ModelFactory` reads.

```ts
type Provider = { id: UUID; name: string; kind: ProviderKind; base_url: string | null;
  enabled: boolean; credentials_set: boolean; credential_fields_set: string[];
  created_at: string; updated_at: string };
// Allowed credential keys per kind: openai/anthropic/google/groq/mistral/openrouter:
// api_key. openai_compatible/ollama: api_key (optional). bedrock: access_key_id,
// secret_access_key, region, session_token (optional).
type ProviderCredentials = Record<string, string>;
```

| Method | Path | Notes |
|---|---|---|
| GET | `/providers` | `Page<Provider>` |
| POST | `/providers` | `{ name; kind; base_url?; credentials: ProviderCredentials; enabled? }` -> `201 Provider`. `base_url` required for `ollama`/`openai_compatible`; must be http(s). |
| PATCH | `/providers/{id}` | `{ name?; base_url?; enabled?; credentials? }`; `credentials`, when present, replaces the stored set whole |
| DELETE | `/providers/{id}` | `409` while a bot uses it; else `204` |
| POST | `/providers/{id}/test` | one tiny live call through `ModelFactory` (`ModelProbe`) -> `{ ok: boolean; latency_ms: number; detail: string \| null }`. The model is one a bot already uses with this provider, else a small default for the kind (none for `ollama` and `openai_compatible`: then `ok: false` and "Choose a model for this provider on a bot first."). On success `detail` is the model name, plus " (can't turn thinking off)" when that model is refused in single-pass mode. On failure `detail` is `model: ErrorType` only, never the provider's message, so no secret can leak. |

```ts
type Price = { id: UUID; provider_kind: ProviderKind; model_name: string;
  input_per_mtok: string; output_per_mtok: string; cache_read_per_mtok: string;
  cache_write_per_mtok: string; source: "default" | "manual" };
```

| Method | Path | Notes |
|---|---|---|
| GET | `/prices` | filters `provider_kind`, `q`; `Page<Price>` |
| PUT | `/prices` | upsert by `(provider_kind, model_name)`; body is `Price` minus `id`/`source`; result has `source: "manual"` |
| DELETE | `/prices/{id}` | `204` |
| GET | `/prices/catalog` | the genai-prices catalog in use -> `{ auto_update: boolean; origin: "bundled" \| "remote"; bundled_version: string; fetched_at: string \| null; models: number; last_attempt_at, last_success_at: string \| null; last_error: string \| null }` |
| POST | `/prices/catalog/refresh` | downloads and checks the latest genai-prices list now, from `api-admin` (needs `providers: edit`). A failed or refused download is not an HTTP error: the old list stays and the result's `last_error` says why. Audited as `price.catalog_refresh` |
| GET | `/prices/catalog/models` | filters `provider_kind`, `q` (max 100); up to 20 catalog models for the price form's suggestions -> `Page<{ provider_kind; model_name; input_per_mtok; output_per_mtok }>` |
| GET | `/prices/in-use` | models bots use or that ran in the last 30 days -> `Page<{ provider_kind; model_name; state: "auto" \| "manual" \| "missing"; price_id: string \| null; input_per_mtok, output_per_mtok: string \| null; bots: string[] }>` |
| POST | `/prices/{id}/revert` | turns a manual row back into the catalog price (`source: "default"`) -> `Price`; `409` when the catalog does not know the model. Audited as `price.revert` |
| POST | `/prices/import-defaults` | copies the `genai-prices` catalog (the data Pydantic AI uses) for every provider kind into the table as `default` rows, without overwriting `manual` rows -> `{ added: number; updated: number; kept_manual: number }`. Unknown cache prices are stored as 0, which means "not set" |

## 8. Settings

```ts
type Settings = {
  gateway_policy: {
    score_half_life_minutes: number;
    warn_at: number; throttle_at: number; ban_at: number;
    throttle_seconds: number; ban_escalation_hours: number[];   // [1, 24, 168]
    permanent_flag_after: number; permanent_flag_window_days: number;
    enforcement: "enforce" | "monitor";        // monitor: log would-be bans, ban no one
    soft_score_cap: number;                    // 30; 1-1000, at or above throttle_at
    hard_points_for_ban: number;               // 10; 1-1000
    medium_events_for_ban: number;             // 4; 1-100
    signal_window_s: number;                   // 3600; 60-604800
    trusted_after_replies: number;             // 5; 1-1000
    trusted_point_factor: number;              // 0.5; 0-1
  };
  answer_mode: "single_pass" | "two_pass";
  test_spend_cap_usd: string;                  // 1.00 until an admin saves another value
  defaults: { limits: BotConfig["limits"] };   // applied to newly created bots
  require_totp: boolean;                       // every dashboard user must set up two-factor
  auto_price_updates: boolean;                 // the worker refreshes model prices daily
  environment: {                                // read-only, from env; never secret values
    chat_domain: string; retention_days: number;
    turnstile_site_key: string;
    turnstile_secret_set: boolean; master_key_set: boolean;
    cloudflare_access_enabled: boolean;
  };
};
```

- `GET /settings` -> `Settings`
- `PATCH /settings` body: any of `gateway_policy`, `answer_mode`, `test_spend_cap_usd`,
  `defaults`, `require_totp`, `auto_price_updates` (each replaced whole; `environment` is rejected) -> `Settings`
- `require_totp` (boolean, default `false`): every dashboard user must use two-factor.
  Switching it on needs the caller to have two-factor (`409` otherwise) and signs out
  everyone without it; saving it again while on changes nothing. Audited in
  `admin.settings.update` as `two_factor_for_everyone` (and `signed_out_users`).
- `auto_price_updates` (boolean, default `true`) in `Settings`/`PATCH /settings` turns the worker's daily
  genai-prices refresh on or off (off for installs without internet)
- `POST /settings/signing-keys/rotate` -> `{ rotated_at: string }`

### Remote access

The [remote console](getting-started/remote-console.md): the dashboard on its own domain
through its own Cloudflare tunnel.

```ts
type RemoteAccess = {
  enabled: boolean; console_domain: string | null; chat_domain: string;
  token_set: boolean;                         // the tunnel token is write-only
  access_team_domain: string | null; access_aud: string | null;
  access_from_environment: boolean;           // CF_ACCESS_* set in the environment win
  console_domain_from_environment: boolean;   // CONSOLE_DOMAIN set: console_domain holds it, locked
  token_from_environment: boolean;            // CONSOLE_TUNNEL_TOKEN set: token_set is true, locked
  connector: { state: "not_deployed" | "stopped" | "starting" | "connected" | "error";
               connections: number; detail: string | null; updated_at: string | null };
  checks: { id: "connector" | "domain" | "access" | "cookies";
            state: "ok" | "warn" | "fail" | "unknown"; title: string; detail: string }[];
  checked_at: string | null;
};
```

- `GET /system/remote-access` (`settings: view`) -> `RemoteAccess`
- `PUT /system/remote-access` (owner only) body `{ enabled; console_domain;
  tunnel_token?; access_team_domain; access_aud }` -> `RemoteAccess`. `tunnel_token` is
  stored sealed: `null` or absent keeps the stored one, `""` clears it.
- `POST /system/remote-access/check` (`settings: view`) -> `RemoteAccess` with fresh
  checks.

### IP lookups (AbuseIPDB)

Who is behind an address in the request log or on a ban. Lookups only: nothing is
reported to AbuseIPDB. The key comes from `ABUSEIPDB_API_KEY` or is saved here
(sealed); the environment wins.

```ts
type IpIntelSettings = {
  configured: boolean; source: "env" | "dashboard" | null;
  key_hint: string | null;                    // "…" + last 4 characters; the key is write-only
  max_age_days: number;                       // report window, 1..365, default 90
};
type IpReputation = {
  ip: string; abuse_confidence_score: number; // 0..100
  total_reports: number; distinct_reporters: number; last_reported_at: string | null;
  country_code: string | null; usage_type: string | null; isp: string | null;
  domain: string | null; hostnames: string[]; is_tor: boolean; is_whitelisted: boolean | null;
  categories: { id: number; name: string; count: number }[];  // top 8
  checked_at: string; cached: boolean; report_url: string;
};
```

- `GET /ip-intel/settings` (`settings: view`) -> `IpIntelSettings`
- `PUT /ip-intel/settings` (`settings: edit`) body `{ api_key?; max_age_days? }` ->
  `IpIntelSettings`. `api_key` absent keeps the saved key, `null` or `""` clears it.
- `GET /ip-intel/lookup?ip=&refresh=false` (`requests: view`) -> `IpReputation`. Cached
  for 24 hours per address and report window; `refresh=true` asks AbuseIPDB again.
  Errors: `400 invalid_ip` (not one public address), `409 ip_intel_not_configured`,
  `429 ip_intel_rate_limited` (with `Retry-After` when AbuseIPDB sent one),
  `502 ip_intel_key_rejected`, `502 ip_intel_unavailable`.

## 9. Users and access

Dashboard users (the API keeps the `/admins` path). `GET` needs `users: view`,
everything else `users: edit`.

| Method | Path | Notes |
|---|---|---|
| GET | `/admins` | `Page<Admin>` |
| POST | `/admins` | `{ email; password (12-256); role: Role; permissions?: Partial<Record<Area, Level>>; totp_required?: boolean }` -> `201 Admin`. `permissions` is required for `custom` and refused for any other role (`422`); areas left out are `none`. TOTP is offered at first login, and required when `totp_required` (default `false`) is true. |
| PATCH | `/admins/{id}` | any of `{ is_active?; password?; role?; permissions?; totp_required? }` -> `Admin`. `totp_required` follows the access rules (not on yourself: `409`; only users you can manage: `403`); switching it on for a user without two-factor ends their sessions. `permissions` alone only for a user who is (or becomes) `custom`, else `422`. `role: "custom"` without `permissions` keeps the access the user has today. A change of role, access or password, or a deactivation, ends that user's sessions. |
| POST | `/admins/{id}/reset-totp` | clears the secret, ends sessions -> `204` |
| DELETE | `/admins/{id}` | -> `204` |

Role presets (`owner` cannot be limited; `custom` uses the stored map):

| Area | owner | editor | viewer |
|---|---|---|---|
| `bots` | edit | edit | view |
| `knowledge` | edit | edit | view |
| `requests` | edit | view | view |
| `bans` | edit | edit | view |
| `playground` | edit | edit | view |
| `cost` | edit | view | view |
| `providers` | edit | view | none |
| `settings` | edit | none | none |
| `users` | edit | none | none |

Which area each route belongs to:

| Area | Routes |
|---|---|
| `bots` | `/bots`, `/bots/{id}`, `/bots/{id}/embed`, `/bots/{id}/media`, `/media/{id}` |
| `knowledge` | `/bots/{id}/sources*`, `/sources/*`, `/bots/{id}/chunks`, `/bots/{id}/images`, `/images/*`, `/bots/{id}/review*`, `/chunks/{id}`, `/bots/{id}/retrieval-preview` (POST, needs only `view`) |
| `requests` | `/requests*`, `/scores/{ip_hash}`, `/overview` |
| `bans` | `/bans*`, `/exemptions*` |
| `playground` | `/playground/*`, `/bots/{id}/test-sets`, `/test-sets/*`, `/test-cases/*`, `/test-runs*` |
| `cost` | `/cost/*` (`POST /cost/calculator` needs only `view`) |
| `providers` | `/providers*`, `/prices*` |
| `settings` | `/settings`, `/settings/signing-keys/rotate` |
| `users` | `/admins*` |
| none | `/auth/me`, `/auth/logout`, `/auth/password`, `/auth/totp/enrol`, `/auth/totp/enrol/confirm`, `/auth/totp/disable` (any signed-in user) |

Refusals:

- `409 conflict`: the change would leave no active owner; changing your own role or
  access; deactivating or deleting yourself; duplicate email.
- `403 forbidden`: someone who is not an owner tries to create or promote an owner,
  to touch an owner's account, to manage a user with wider access than their own, or
  to grant more access than they have.
- `422 validation_error`: unknown role, area or level, `permissions` with a non-custom
  role, extra fields.

Every change is audited as `admin.admin.create|update|reset_totp|delete` with the
target id, changed field names, and the resulting `role`, `permissions` and
`two_factor_required` (the user's `totp_required`).

## 10. Overview

`GET /overview?range=24h|7d|30d&bot_id=` ->

```ts
type Overview = {
  range: string;
  series: { bucket: string; by_label: Partial<Record<ReplyLabel, number>>;
            verifications: number; blocks: number }[];   // hourly for 24h, daily else
  totals: { messages: number; answered: number; deflected: number; blocked: number;
            verifications: number };
  spend: { today_usd: string; per_bot: { bot_id: UUID; name: string; today_usd: string;
           cap_usd: string }[] };
  pending: { held_items: number; permanent_review: number; failed_sources: number };
};
// verifications = distinct chat sessions in the bucket (successful verifications are not logged
// one by one, so this is a lower bound); blocks = security rows with outcome "blocked".
// deflected = off_topic + sensitive; blocked totals count the security blocks.
```

## 11. Model playground and test sets

Runs go through the real pipeline in test mode (gateway checks skipped), built from the same
`AnswerPipelineAssembly` as the public app. Test usage is stored with `is_test=true` (and, for test
runs, tied to the result row) and counts against `test_spend_cap_usd`, shared by all bots, never a
bot's cap. The cap is checked before every run and every test case. `overrides.answer` also drops the
bot's fallback model for that run.

```ts
type Overrides = { answer?: ModelRef | null; judge?: ModelRef | null };
type Message = { role: "user" | "assistant"; text: string };   // last must be user, max 12
type RunResult = {
  reply: string; label: ReplyLabel; language: string | null; images: KImage[];
  searches: { query: string; passages: { chunk_id: UUID; score: number; text: string;
              via: "search"|"section"|"entity"|"link"; matched: string[] }[] }[];
  cited_chunk_ids: UUID[];
  checks: { grounding: "passed" | "failed" | "skipped"; judge_verdict: string | null };
  stages: StageUsage[];
  totals: { input_tokens: number; output_tokens: number; cache_read_tokens: number;
            model_requests: number; tool_calls: number; latency_ms: number; cost_usd: string };
};
```

| Method | Path | Notes |
|---|---|---|
| POST | `/playground/run` | `{ bot_id; messages: Message[]; overrides?: Overrides }` -> `RunResult`. `429 test_cap_reached` when the daily test cap is hit. |
| POST | `/playground/compare` | `{ bot_id; messages; setups: { label: string; overrides: Overrides }[] (1-4) }` -> `{ results: { label: string; result: RunResult \| null; error: string \| null }[] }` (setups run concurrently; one failing does not fail the rest) |

```ts
type ExpectedOutcome = "answered"|"not_in_knowledge"|"deflected"|"refused"|"pleasantry";
// deflected = off_topic | sensitive; refused = injection | abusive.
type TestSet = { id: UUID; bot_id: UUID; name: string; case_count: number; created_at: string };
type TestCase = { id: UUID; test_set_id: UUID; question: string; history: Message[];
                  expected: ExpectedOutcome; must_mention: string[]; must_not_mention: string[] };
type TestRun = { id: UUID; test_set_id: UUID | null; bot_id: UUID; overrides: Overrides;
                 status: "queued"|"running"|"done"|"failed"|"cancelled";
                 totals: { cases: number; passed: number; failed: number;
                           input_tokens: number; output_tokens: number; cost_usd: string;
                           avg_input_tokens: number; avg_output_tokens: number;
                           avg_cost_usd: string };
                 started_at: string };
type TestRunResult = { id: UUID; test_case_id: UUID | null; question: string; reply: string;
                       label: ReplyLabel; passed: boolean | null; trace: RunResult | null };
```

| Method | Path | Notes |
|---|---|---|
| GET / POST | `/bots/{id}/test-sets` | list `Page<TestSet>` / create `{ name }` |
| PATCH / DELETE | `/test-sets/{id}` | rename `{ name }` / delete with cases and runs |
| GET / POST | `/test-sets/{id}/cases` | list / create `TestCase` minus ids (max 200 per set) |
| PATCH / DELETE | `/test-cases/{id}` | partial update / delete |
| POST | `/test-sets/{id}/runs` | `{ overrides?: Overrides }` -> `202 TestRun`. Runs in the background inside the admin process, one case after another (`queued` -> `running` -> `done`). Totals are saved after every case. A run ends `failed` (partial results kept) when the test cap is reached or something breaks, and also when the admin app shuts down while it is going. `cancel` ends it as `cancelled`. A case passes when its `expected` outcome matches the reply label and the `must_mention` / `must_not_mention` phrases check out (case-insensitive). |
| GET | `/test-runs` | filters `test_set_id`, `bot_id`; `Page<TestRun>` |
| GET | `/test-runs/{id}` | `TestRun & { results: TestRunResult[] }`. Poll every 2-3 s while `queued`/`running` with `?include_results=false` (a single cheap row, `results: []`); fetch once with results when `done`. |
| POST | `/test-runs/{id}/cancel` | `TestRun` |

## 12. Cost analysis

Prices come from the price table, then the built-in `genai-prices` catalog (the same lookup the
pipeline uses when it records spend). A model in neither costs `0`. `unpriced_models` lists models
used that have no row in the price table.

### `GET /cost/actual`
Query: `group_by=bot|day|stage|model|outcome` (required), `from`, `to` (default last 30
days, max 366), `bot_id`, `include_tests=false`.

```ts
type ActualSpend = {
  group_by: string; from: string; to: string;
  rows: { key: string; label: string; messages: number; input_tokens: number;
          output_tokens: number; cost_usd: string }[];
  summary: { total_usd: string; answered_messages: number;
             cost_per_answered_usd: string | null;
             refusal_share: number; abuse_share: number };   // 0-1 shares of spend
  cap: { bot_id: UUID; name: string; spent_today_usd: string; cap_usd: string }[];
  top_sessions: { session_id: string; bot_id: UUID; messages: number; cost_usd: string }[];
  unpriced_models: string[];
};
```

Outcome keys: `answered` (labels answered, pleasantry), `refused` (not_in_knowledge, injection,
abusive), `deflected` (off_topic, sensitive), `blocked` (everything else, including usage with
no request row). `abuse_share` is the share of spend on injection and abusive messages.

### `GET /cost/token-averages?bot_id=`
Per-stage averages for the calculator, with where they came from:
`{ stages: { stage: StageName; input_tokens: number; output_tokens: number;
cache_read_tokens: number; model_requests: number; source: "traffic"|"tests"|"none";
samples: number }[] }`. Only stage rows that made a model request count. Token figures are
averages **per model request** (summed tokens divided by summed requests), and `model_requests` is
the average number of requests per stage run (`samples` runs). That is exactly what the calculator
multiplies. Traffic is used when `samples >= 50`, else test runs, else `none`.

### `POST /cost/calculator`

```ts
type CalculatorRequest = {
  conversations_per_day: number;            // 0-1e7
  messages_per_conversation: number;        // 1-100
  outcome_mix: { answered: number; refused: number; pleasantry: number; blocked: number }; // fractions, sum to 1
  setups: {                                  // 1-6, first is "current"
    label: string;
    models: { answer: ModelRef | null; judge: ModelRef | null };  // null = stage unused
  }[];
  stage_tokens: Record<"answer"|"judge", { input_tokens: number; output_tokens: number;
                cache_read_tokens: number; model_requests: number }>; // typed in or from token-averages
  daily_cap_usd?: string;
};
type CalculatorResponse = {
  setups: {
    label: string; cost_per_message_usd: string; cost_per_conversation_usd: string;
    cost_per_day_usd: string; cost_per_month_usd: string;
    per_stage: { stage: StageName; model_name: string; cost_per_call_usd: string;
                 share: number }[];
    conversations_per_day_at_cap: number | null;
    unpriced: string[];
  }[];
};
```

Month is 30 days. The calculator is `scb_core.pipeline.CostCalculator`, the only cost estimator in
the code base. Answered and refused messages make the answer call. The judge runs only on answered
messages, and the calculator assumes it runs on every one of them, so the judge share is an upper
bound. A `null` stage is skipped. Cost of a stage run is the price of one request times
`model_requests`. `blocked` and `pleasantry` messages never reach a model and cost nothing. A setup
that names a provider that does not exist is refused with `422` (`fields` path `body.setups`).

## 13. OpenAPI

`/docs`, `/redoc` and `/openapi.json` exist only when `ENVIRONMENT != production`.

## 14. Upload rules (summary)

Max 1 GB per knowledge file and per request (1 MB for logos). Uploads are streamed to `MEDIA_DIR/.staging` in 1 MB pieces, hashed and checked there, then renamed into place, so a large file costs disk space, not memory. A refused or failed upload leaves nothing behind in staging. Extension must be allowed and the file
signature must agree (PDF `%PDF`, images by magic bytes, OOXML must be a ZIP with the
expected parts, text types must be valid UTF-8 without NUL bytes). SVG and executables
are never accepted. Stored names are random; the original name is kept only as metadata.
