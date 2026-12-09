# Challenge, Turnstile and session key

How a visitor turns "I opened the chat" into a verified session.

```mermaid
sequenceDiagram
    autonumber
    actor V as Visitor
    participant W as Widget iframe
    participant G as Gateway api-public
    participant R as Redis
    participant T as Cloudflare Turnstile
    V->>W: Opens the chat
    W->>G: POST /v1/session/challenge {ticket}
    G->>G: Verify ticket signature, expiry, ip hash
    G->>R: Banned? Challenge rate under 5 per 10 min?
    G->>R: SET challenge:{id} with nonce, ip_hash, ua_hash, origin (valid 120 s)
    G-->>W: {challenge_id, nonce, action: chat}
    W->>T: Render Turnstile (action=chat, cData=nonce)
    T-->>W: turnstile_token
    W->>G: POST /v1/session/verify {challenge_id, turnstile_token}
    G->>R: GETDEL challenge:{id} (single use)
    G->>T: siteverify (secret, token, remoteip)
    T-->>G: success, hostname, action, cdata
    G->>G: Require hostname, action chat, cdata equals nonce, ip and ua unchanged
    G->>R: Create session:{sid} (seq 0, budget, bound to ip and ua hash)
    G-->>W: {session_key, expires_in, messages_left}
    W->>W: Store key in sessionStorage
```

## Why each step exists

| Step | Reason |
|---|---|
| Embed ticket in the challenge request | Proves the request came from a real embed page load, from this address and this parent site |
| Challenge stored with a nonce | Gives each Turnstile solve a single, server-chosen purpose |
| Turnstile `cData = nonce` | Binds the human check to *this* challenge. A token solved elsewhere carries a different (or no) cData |
| `action = "chat"` | A token from another Turnstile action on your account is refused |
| `hostname == chat.<domain>` | Refuses tokens solved on any other site |
| Single-use consume | Replaying a verify request fails |
| IP and UA hash unchanged | Refuses a solve done on one machine and spent on another |
| 5 challenges per 10 minutes per IP | Challenges cannot be farmed |

## Failure paths

```mermaid
flowchart TD
    A["POST /v1/session/challenge"] --> B{"Ticket valid and IP matches?"}
    B -->|"bad signature"| F1["401 reverify + score failed verification"]
    B -->|"expired or other address"| F1b["401 reverify, no score"]
    B -->|yes| C{"Banned or over rate?"}
    C -->|banned| F2["403 blocked"]
    C -->|over rate| F3["429 slow_down + score rate limit"]
    C -->|ok| D["Challenge issued"]
    D --> E["POST /v1/session/verify"]
    E --> G{"Challenge exists and unused?"}
    G -->|"unknown or used"| F4["401 reverify + score failed verification"]
    G -->|"expired or other address"| F4b["401 reverify, no score"]
    G -->|yes| H{"siteverify success and all fields match?"}
    H -->|no| F5["401 reverify + score failed verification"]
    H -->|yes| OK["Session created"]
```

Any failure returns no session. Failures that look like tampering add score (failed verification: 4 points). An expired ticket or challenge, or a request from another address, is refused without score, because honest visitors hit those too. If Turnstile cannot be reached the answer is `503 unavailable` and nothing is scored. Responses carry only a coarse code, never which check failed.

## The session key

On success the server creates `session:{sid}` in Redis and returns a signed key:

```
v1.<kid>.<base64url payload>.<base64url hmac-sha256>
```

The payload holds the audience, issue and expiry times and the claims `{sid, bot_id, ip_hash, ua_hash}`. The `kid` selects the signing key, so rotation never invalidates live sessions. See [Session lifecycle](session-lifecycle.md).

## Re-verification

A visitor with a live session is not challenged again when moving between host pages in the same tab. They are challenged again when:

- the message budget (default 10) is used up
- the session expires (10 minutes idle, 30 absolute)
- a score threshold forces it (score at or above the throttle threshold, 20 by default)
- the server answers `401 reverify` for any reason

The widget handles this by silently running challenge and verify again, showing Turnstile only if Cloudflare asks for interaction.
