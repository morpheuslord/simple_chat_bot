# Public API

Served by `api-public` on port 8080, reachable only through the Cloudflare Tunnel at `https://CHAT_DOMAIN`. All request and response bodies are JSON unless stated.

## Endpoint list (complete)

| Method | Path | Purpose |
|---|---|---|
| GET | `/loader.js` | Static loader: draws the bubble, opens the iframe |
| GET | `/embed/{public_id}` | Embed page (HTML) |
| GET | `/static/widget/widget.js` and `/static/widget/widget.css` | Widget assets, versioned, immutable cache |
| GET | `/media/{bot_id}/logo` | Bot logo and bubble icon |
| GET | `/v1/media/{image_id}?sig=...` | Knowledge image, only with a valid short-lived signature |
| POST | `/v1/session/challenge` | Start verification |
| POST | `/v1/session/verify` | Turn a Turnstile pass into a session key |
| POST | `/v1/chat` | Send one message, get one answer |

Every other path returns `404` with no body. There are no OpenAPI or `/docs` routes.

## Common requirements

- The request must carry `CF-Connecting-IP` (added by Cloudflare). Without it the request is rejected.
- Bodies are JSON with `Content-Type: application/json`.
- Chat bodies are limited to 2 KB.

## Errors

```json
{ "error": "reverify", "request_id": "..." }
```

| `error` | Status | Meaning | Client should |
|---|---:|---|---|
| `reverify` | 401 | Session or ticket not valid | Run challenge and verify again |
| `slow_down` | 429 | A rate limit was hit. `Retry-After` header set | Wait, then retry |
| `blocked` | 403 | Address or request not allowed | Stop |
| `unavailable` | 503 | Bot unavailable, provider down, or spend cap reached | Show the bot's unavailable message |
| `bad_request` | 400 | Malformed body, wrong type, too long | Fix the request |

Responses never say which internal check failed.

## `GET /loader.js`

Static script. The host page includes it:

```html
<script src="https://CHAT_DOMAIN/loader.js" data-bot="<public_id>" async></script>
```

## `GET /embed/{public_id}[?mode=bubble|panel]`

Returns HTML. The loader opens it with `mode=bubble` (the iframe starts bubble-sized and asks the parent to resize when opened). A plain `<iframe>` embed omits the parameter and gets `panel` (the chat fills the iframe).

Required headers: `Sec-Fetch-Dest: iframe` and a `Referer` whose origin is in the bot's allowed list. Otherwise the neutral unavailable page is returned.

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
  "look": { "title": "...", "bubble_position": "bottom-right", "colors": {}, "theme": "auto" },
  "messages": { "greeting": "...", "privacy_notice": "..." },
  "max_message_chars": 500
}
```

## `POST /v1/session/challenge`

Request:

```json
{ "ticket": "<embed ticket>" }
```

Response `200`:

```json
{ "challenge_id": "c_...", "nonce": "...", "action": "chat" }
```

Render Turnstile with `action: "chat"` and `cData: <nonce>`. The challenge lives 120 seconds and works once.

## `POST /v1/session/verify`

Request:

```json
{ "challenge_id": "c_...", "turnstile_token": "<token from Turnstile>" }
```

Response `200`:

```json
{ "session_key": "v1.<kid>.<payload>.<mac>", "expires_in": 600, "messages_left": 10 }
```

Failure: `401 reverify`, with score added.

## `POST /v1/chat`

Headers:

| Header | Value |
|---|---|
| `Authorization` | `Bearer <session_key>` |
| `X-Seq` | Integer, starts at 1, increases by exactly 1 per message |
| `Content-Type` | `application/json` |

Body (exactly this, no extra fields):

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
| `images` | Zero or more signed thumbnails with optional captions |
| `messages_left` | Messages left before re-verify |
| `notice` | `"warning"` when the address's score reached the warning threshold, else `null` |

## `GET /v1/media/{image_id}?sig=<media token>`

Returns image bytes when the signature is valid, unexpired and for this image. Served with `nosniff`.

## postMessage between loader and iframe

Exact origins only.

| From | To | Message |
|---|---|---|
| iframe | parent | `{"type":"scb:open"}`, `{"type":"scb:close"}`, `{"type":"scb:resize","height":<int>}` |
| parent | iframe | `{"type":"scb:toggle"}` |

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
