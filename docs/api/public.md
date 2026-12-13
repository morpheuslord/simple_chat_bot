# Public API

Served by `api-public` on port 8080, reachable only through the Cloudflare Tunnel at `https://CHAT_DOMAIN`. All request and response bodies are JSON unless stated.

## Endpoint list (complete)

| Method | Path | Purpose |
|---|---|---|
| GET | `/loader.js` | Static loader: creates the chat iframe and resizes it |
| GET | `/embed/{public_id}` | Embed page (HTML) |
| GET | `/static/widget/widget.js` and `/static/widget/widget.css` | Widget assets, versioned, immutable cache |
| GET | `/static/widget/chunk-<hash>.js` | Diagram renderer (mermaid) chunks, loaded by `widget.js` only when a reply holds a diagram; immutable cache |
| GET | `/media/{public_id}/logo` | Bot logo (public, cached 5 minutes) |
| GET | `/media/{public_id}/bubble-icon` | Image on the closed chat bubble (public, cached 5 minutes) |
| GET | `/v1/media/{image_id}?sig=...` | Knowledge image, only with a valid short-lived signature |
| POST | `/v1/session/challenge` | Start verification |
| POST | `/v1/session/verify` | Turn a Turnstile pass into a session key |
| POST | `/v1/chat` | Send one message, get one answer |

Every other path, and every wrong method on a known path, returns `404` with no body. There are no OpenAPI or `/docs` routes. `/healthz` also exists, but only answers callers that did not come through Cloudflare (see [Monitoring](../operations/monitoring.md)). Through the tunnel it is a plain `404`.

## Common requirements

- The request must carry exactly one `CF-Connecting-IP` header (added by Cloudflare). Without it the API routes answer `400 bad_request`, the embed page shows the unavailable page and media answers `404`.
- `POST` bodies are JSON with `Content-Type: application/json` (an optional `charset=utf-8` is accepted) and at most 2 KB (2048 bytes).
- `POST /v1/session/*` and `POST /v1/chat` also need `Origin` equal to the chat origin (`https://CHAT_DOMAIN`) and `Sec-Fetch-Site: same-origin`. A browser sets these when the widget calls its own origin.
- Every response carries an `X-Request-Id` header. The same id is in the error body and in the [request log](../dashboard/requests.md).

## Errors

```json
{ "error": "reverify", "request_id": "..." }
```

A `blocked` answer for a ban also says when to try again and which ban it is. `retry_after_s` matches the `Retry-After` header and is `null` for a ban with no end. `reference` is a short code such as `B-1A2B3C4D` that the visitor can quote to the site owner, who finds the same code on the Bans page.

```json
{ "error": "blocked", "request_id": "...", "retry_after_s": 3540, "reference": "B-1A2B3C4D" }
```

| `error` | Status | Meaning | Client should |
|---|---:|---|---|
| `reverify` | 401 | Session or ticket not valid | Run challenge and verify again |
| `slow_down` | 429 | A rate limit was hit. `Retry-After` header set | Wait, then retry |
| `blocked` | 403 | The address is banned (or has just crossed the ban threshold). `Retry-After` and `retry_after_s` are set for temporary bans; `reference` names the ban | Stop |
| `unavailable` | 503 | Bot unknown, disabled or no longer allowed on this site, Turnstile unreachable, or an unexpected server error | Show an unavailable message |
| `bad_request` | 400 | Missing client IP, wrong `Origin` or `Sec-Fetch-Site`, malformed body, wrong type, too long, bad `X-Seq` | Fix the request |

Responses never say which internal check failed.

!!! note "Provider trouble and the spend cap are not HTTP errors"
    When the model provider fails, no answer model is configured, or the bot's daily spend cap is reached, `POST /v1/chat` still answers `200`. The reply is the bot's `unavailable` message with `"label": "unavailable"`, and no score is added.

## `GET /loader.js`

Static script, cached for 5 minutes and loadable cross-origin. The host page includes it:

```html
<script src="https://CHAT_DOMAIN/loader.js" data-bot="<public_id>" async></script>
```

Optional attribute: `data-position="left"` or `data-position="right"` pins the chat to that bottom corner. Without it, the frame follows the bot's own `look.bubble_position`, which the widget reports in its `scb:layout` message (see below). Any other value is ignored. The loader only creates and sizes the iframe. The launcher itself is drawn by the widget inside the iframe.

## `GET /embed/{public_id}[?mode=bubble|panel]`

Returns HTML. The server ignores `mode`. The widget reads it from its own URL: the loader opens the iframe with `mode=bubble` (the iframe starts bubble-sized and the widget asks the parent to resize it when opened). A plain `<iframe>` embed omits the parameter and gets `panel` (the chat fills the iframe).

Required headers: `Sec-Fetch-Dest: iframe` and a `Referer` whose origin is in the bot's allowed list. Otherwise the neutral unavailable page is returned (with status `200`, so nothing can be probed).

Response headers include `Content-Security-Policy: frame-ancestors <allowed origins>`.

The page carries data for the widget:

```html
<script type="application/json" id="scb-config">{ ... }</script>
```

```json
{
  "bot_id": "b_xxxx",
  "ticket": "<embed ticket>",
  "allowed_origins": ["https://www.company.com"],
  "turnstile_site_key": "0x4AAAAAAA...",
  "look": {
    "title": "...",
    "logo_media_id": null,
    "logo_url": null,
    "bubble_icon_url": null,
    "bubble_position": "right",
    "colors": { "accent": "#2563EB", "background": "#FFFFFF", "text": "#111827" },
    "placeholder": "Type your question...",
    "theme": "auto"
  },
  "messages": { "greeting": "...", "privacy_notice": "..." },
  "max_message_chars": 500,
  "diagrams": true
}
```

The page loads `widget.js` as an ES module (`<script type="module">`), so it can import its diagram chunks from the same folder. The CSP is unchanged by this: `script-src 'self'` covers the chunks and `style-src` stays `'self'` (see [Diagrams in the chat iframe](../concepts/threat-model.md#diagrams-in-the-chat-iframe)).

## `POST /v1/session/challenge`

Request:

```json
{ "ticket": "<embed ticket>" }
```

Response `200`:

```json
{ "challenge_id": "...", "nonce": "...", "action": "chat" }
```

Render Turnstile with `action: "chat"` and `cData: <nonce>`. The challenge lives 120 seconds and works once. Limit: 5 challenges per address per 10 minutes.

## `POST /v1/session/verify`

Request:

```json
{ "challenge_id": "...", "turnstile_token": "<token from Turnstile>" }
```

Response `200`:

```json
{ "session_key": "v1.<kid>.<payload>.<mac>", "expires_in": 600, "messages_left": 10 }
```

Failure: `401 reverify`. Most failures add score (failed verification, 4 points). An expired challenge, or one solved from another address, is refused without score. If Turnstile itself is unreachable the answer is `503 unavailable`, never scored.

## `POST /v1/chat`

Headers:

| Header | Value |
|---|---|
| `Authorization` | `Bearer <session_key>` |
| `X-Seq` | Integer from 1, increases by exactly 1 per message. A new session starts again at 1 |
| `Content-Type` | `application/json` |

Body (exactly this, no extra fields). `message` is 1 to 2000 characters and must not be blank or contain NUL. The bot's own `max_message_chars` (default 500) is checked as well:

```json
{ "message": "What does the Business plan include?" }
```

Response `200`:

```json
{
  "reply": "The Business plan includes SSO (SAML and OIDC) and audit logs.",
  "label": "answered",
  "images": [
    { "url": "/v1/media/6f1c...?sig=...", "caption": "Architecture overview" }
  ],
  "messages_left": 9,
  "notice": null
}
```

| Field | Notes |
|---|---|
| `label` | One of `pleasantry`, `answered`, `not_in_knowledge`, `off_topic`, `sensitive`, `injection`, `abusive`, `unavailable` |
| `images` | Zero or more signed image URLs with the image's caption (`null` when the source had none). Only images that are still `approved` when the reply is sent are included |
| `messages_left` | Messages left before re-verify |
| `notice` | `"warning"` when the address's score is at or above the warning threshold (including throttled), else `null` |

## `GET /v1/media/{image_id}?sig=<media token>`

Returns image bytes when the signature is valid, unexpired, for this image, and the session it was issued for still exists. Every failure is an empty `404`. Served with `nosniff`, a locked-down CSP and `Cache-Control: private, max-age=300`.

## postMessage between loader and iframe

Exact origins only: the loader accepts messages only from the chat origin and only from its own iframe, and the widget posts only to the parent origin it was embedded by.

| From | To | Message |
|---|---|---|
| iframe | parent | `{"type":"scb:open"}`, `{"type":"scb:close"}` |
| iframe | parent | `{"type":"scb:layout","side":"left"\|"right","margin_x":<int>,"margin_y":<int>,"closed_width":<int>,"closed_height":<int>,"open_width":<int>,"open_height":<int>}` |
| iframe | parent | `{"type":"scb:resize","height":<int>}` (still accepted by the loader; the 0.1.1 widget sends `scb:layout` instead) |
| parent | iframe | `{"type":"scb:toggle"}` (the widget accepts it, the loader does not send it) |

### `scb:layout`

New in 0.1.1. The widget works out the frame it needs from the bot's look (launcher size and shape, teaser, panel size, distance from the corner, shadow) and sends it whenever that changes, for example when the teaser appears or the pill label is measured. All sizes are CSS pixels, rounded to whole numbers.

| Field | Meaning |
|---|---|
| `side` | `left` or `right`, from `look.bubble_position` |
| `margin_x`, `margin_y` | Distance from the viewport edge to the frame (the look's offset minus the room the widget keeps inside the frame) |
| `closed_width`, `closed_height` | Frame size while the chat is closed, including the teaser when it shows |
| `open_width`, `open_height` | Frame size while the chat is open |

The loader ignores a message unless `side` is valid and every number is finite. It then clamps margins to 0..64 and sizes to 40..1200, never makes the frame larger than the viewport minus the margins, and still goes full screen when the chat is open on a viewport 520 px wide or less. A bot with the default look reports 80 x 80 closed and 404 x 680 open with a 12 px margin, the 0.1.0 frame. Until the first `scb:layout` arrives the loader uses those defaults.

The script tag's `data-position` wins over `side`. Without it, the frame follows `side`, so the bot's position set in the dashboard applies without changing the snippet.

## A complete client in curl

```bash
# 1. challenge (needs a real embed ticket from the embed page)
curl -s https://chat.example.com/v1/session/challenge \
  -H 'Content-Type: application/json' \
  -d '{"ticket":"<ticket>"}'

# 2. verify (needs a real Turnstile token for that nonce)
curl -s https://chat.example.com/v1/session/verify \
  -H 'Content-Type: application/json' \
  -d '{"challenge_id":"<id>","turnstile_token":"<token>"}'

# 3. chat
curl -s https://chat.example.com/v1/chat \
  -H 'Authorization: Bearer <session_key>' \
  -H 'X-Seq: 1' \
  -H 'Content-Type: application/json' \
  -H 'Origin: https://chat.example.com' \
  -H 'Sec-Fetch-Site: same-origin' \
  -d '{"message":"hello"}'
```

This is for understanding, not an integration path. Steps 1 and 2 need a browser that can solve Turnstile for the chat hostname, which is the point.
