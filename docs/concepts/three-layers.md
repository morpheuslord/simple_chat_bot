# The three layers

Every chat message passes three layers before it reaches a model. Each layer defends against a different failure.

```mermaid
flowchart LR
    subgraph L1["Layer 1: source lock"]
        A1["frame-ancestors CSP"]
        A2["Sec-Fetch-Dest and Referer"]
        A3["Embed ticket"]
    end
    subgraph L2["Layer 2: human check"]
        B1["Server challenge + nonce"]
        B2["Turnstile with cData = nonce"]
        B3["siteverify checks"]
    end
    subgraph L3["Layer 3: session"]
        C1["Signed session key"]
        C2["IP and UA binding"]
        C3["Sequence number"]
        C4["Message budget"]
    end
    L1 --> L2 --> L3 --> M["Message pipeline"]
```

## Layer 1: source lock

**Goal:** make the chat render only on sites you allow.

The loader script on the host page creates a bubble and an iframe that points at `/embed/{public_id}`. The embed page is served with a `Content-Security-Policy: frame-ancestors <allowed origins>` header. Browsers refuse to display the page inside any other site. That is a browser-enforced rule, not a request header anyone can forge.

Extra checks on the embed request:

- `Sec-Fetch-Dest` must be `iframe`.
- The `Referer` origin must be in the bot's allowed list.
- If either check fails, the visitor gets a neutral "chat unavailable" page (the same page as for unknown bot IDs, so IDs cannot be probed) and the address gets score.
- Inside the browser, the widget also compares `location.ancestorOrigins` and `document.referrer` with the allowed origins, and stays inert on a mismatch.

The page embeds a short-lived **embed ticket**. It is not a secret. It is a signed statement of `{bot_id, parent_origin, ip_hash, issued_at}` valid for 10 minutes, and it ties the following steps to this page load, this address and this parent site.

!!! note "What layer 1 does not do"
    A script can forge `Referer` and `Sec-Fetch-Dest`. That is fine. Layer 1 stops casual misuse and site copying. Layers 2 and 3 handle scripts.

## Layer 2: Turnstile bound to a server challenge

**Goal:** make each session cost a human check, and make that check unusable anywhere else.

Verification is **lazy**. It starts when the visitor first opens the chat, not at page load, so ordinary browsing never touches challenge limits or scores.

1. The widget sends its embed ticket to `POST /v1/session/challenge`.
2. The server validates the ticket, checks the address is not banned and under the challenge rate, and stores a challenge in Redis for 120 seconds.
3. The widget renders Turnstile with `action = "chat"` and `cData = nonce`.
4. The widget sends the Turnstile token to `POST /v1/session/verify`.
5. The server atomically consumes the challenge (single use) and asks Cloudflare to verify. It requires `success`, `hostname` equal to your chat domain, `action == "chat"`, `cdata == nonce`, and an unchanged IP hash and user-agent hash.

A Turnstile token solved on another site, for another challenge, or replayed, is useless. Challenges cannot be farmed faster than the per-IP rate.

## Layer 3: time-bound session key

**Goal:** prove, cheaply, on every message, that this request belongs to a verified session.

On a successful verify the server creates a session in Redis and returns a **session key**: an HMAC-SHA256 signed token of `{sid, bot_id, ip_hash, ua_hash, exp, kid}`.

| Property | Default |
|---|---|
| Idle lifetime | 10 minutes |
| Absolute lifetime | 30 minutes |
| Messages per session | 10, then re-verify |
| Signing key rotation | daily; previous key accepted until its tokens expire |
| Storage | the iframe's own `sessionStorage` (no cookies) |

`sessionStorage` is partitioned per host site and per tab by browsers, so the host page cannot read it. It survives navigation between host pages in the same tab (so the conversation continues) and vanishes when the tab closes. The strict CSP on the embed page protects it.

Each chat request carries `Authorization: Bearer <session key>` and `X-Seq: <n>`. The server accepts only `last + 1`, atomically, which blocks replay and parallel flooding.

## What each layer stops

| Attack | L1 | L2 | L3 |
|---|---|---|---|
| Copy the embed onto another website | stops | | |
| Open the embed URL in a plain tab | stops | | |
| Script calling `/v1/chat` with no session | | stops | stops |
| Reuse one Turnstile solve for many sessions | | stops | |
| Replay a captured chat request | | | stops |
| Steal a session key and use it from another network | | | stops |
| Fire 50 requests in parallel with one key | | | stops |
