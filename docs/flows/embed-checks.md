# Embed page checks

`GET /embed/{public_id}` is where the source lock is enforced.

```mermaid
flowchart TD
    R["GET /embed/public_id"] --> IP{"Exactly one valid<br/>CF-Connecting-IP?"}
    IP -->|no| UNA["Neutral unavailable page"]
    IP -->|yes| BOT{"Bot exists and enabled?"}
    BOT -->|no| UNA
    BOT -->|yes| BAN{"Address banned?"}
    BAN -->|yes| UNA
    BAN -->|no| SF{"Sec-Fetch-Dest is iframe?"}
    SF -->|no| FAIL["Unavailable page + score"]
    SF -->|yes| RM{"Referer present?"}
    RM -->|no| UNA
    RM -->|yes| RF{"Referer origin in allowed list?"}
    RF -->|no| FAIL
    RF -->|yes| TK["Mint embed ticket<br/>bot, parent origin, ip hash, issued at"]
    TK --> PAGE["Serve embed HTML<br/>CSP frame-ancestors allowed origins"]
```

## Step by step

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant G as Gateway
    participant DB as Postgres
    participant R as Redis
    B->>G: GET /embed/b_xxx (Sec-Fetch-Dest, Referer, CF-Connecting-IP)
    G->>G: Read IP only from CF-Connecting-IP
    G->>DB: Load bot by public_id
    G->>R: Is the address banned? (in-process list, reloaded when the ban version changes)
    alt bot unknown or disabled, address banned, or Referer missing
        G-->>B: Neutral "chat unavailable" page
    else header or referer mismatch
        G->>R: Add score (header mismatch)
        G-->>B: Neutral "chat unavailable" page
    else all checks pass
        G->>G: Sign embed ticket (10 minutes)
        G-->>B: HTML + CSP + scb-config JSON
    end
```

## The checks, in order

1. **IP trust.** The visitor IP is read **only** from `CF-Connecting-IP`. It is trustworthy because the public app is reachable only through `cloudflared`. A missing or malformed header (or more than one) gets the unavailable page and no score.
2. **Bot check.** The id must look like a public id, and the bot must exist and be enabled. Unknown and disabled bots look identical to visitors, so IDs cannot be probed.
3. **Ban check.** A banned address gets the unavailable page.
4. **`Sec-Fetch-Dest: iframe`.** Opening the URL in a tab, or fetching it from a script, fails.
5. **`Referer`** must be present, and its origin must be in the bot's allowed list. A missing `Referer` is refused and logged but **not scored**, because some privacy settings strip it. A present but wrong one is scored as a header mismatch.
6. **Response headers.** `Content-Security-Policy: frame-ancestors <allowed origins>` makes the browser refuse rendering inside other sites. The page's own CSP forbids inline scripts and allows only the widget files and Turnstile.
7. **Embed ticket.** HMAC-signed `{bot_id, parent_origin, ip_hash, issued_at}`, valid 10 minutes.

## What is in the page

The embed page includes a JSON block:

```html
<script type="application/json" id="scb-config">{ ... }</script>
```

```json
{
  "bot_id": "b_xxxx",
  "ticket": "v1....",
  "allowed_origins": ["https://www.company.com"],
  "turnstile_site_key": "0x4AAA...",
  "look": { "title": "Acme Assistant", "bubble_position": "right", "theme": "auto" },
  "messages": { "greeting": "Hi!", "privacy_notice": "..." },
  "max_message_chars": 500
}
```

Nothing in it is secret. The Turnstile **site** key is public by design.

## Checks inside the browser

After the page loads, the widget also compares `location.ancestorOrigins` (where the browser supports it) and `document.referrer` with `allowed_origins`. On a mismatch the widget stays **inert**: no challenge, no chat.

## What a failure looks like

| Failure | Visitor sees | Score event |
|---|---|---|
| Missing or malformed `CF-Connecting-IP` | "Chat unavailable" | none |
| Unknown or disabled bot | "Chat unavailable" | none |
| Banned address | "Chat unavailable" | none |
| `Sec-Fetch-Dest` not `iframe` | "Chat unavailable" | header or origin mismatch (5) |
| Referer missing | "Chat unavailable" | none (logged only) |
| Referer not allowed | "Chat unavailable" | header or origin mismatch (5) |
| Framed by a site not on the list | Browser blocks the frame | none (the server cannot see it) |
