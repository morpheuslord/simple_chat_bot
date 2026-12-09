# Threat model and security stance

## The honest position

Anything that runs in a visitor's browser is public. The visitor can read it, copy it and run it somewhere else. So this platform does **not** pretend to hide a key in the page. It accepts that a determined attacker can drive the chat endpoint from a script, and instead makes that attack:

- **Expensive**: the attacker must pass a Turnstile challenge for every session, within per-address rate limits, from an address that is not banned.
- **Pointless**: the bot only answers from its knowledge base, so there is nothing valuable to extract and it is useless as a free general-purpose model.
- **Visible**: every request is logged, scored and bannable from a private dashboard.

## Who we defend against

| Attacker | Goal | What stops them |
|---|---|---|
| Curious visitor | Ask the bot anything, as if it were ChatGPT | Single-pass answering, label routing, refusal messages |
| Prompt injector | Make the bot reveal its prompt, secrets or ignore its rules | Rule-based input guard, quoted-data prompting, model text discarded for non-answer labels, grounding check |
| Script operator | Call `/v1/chat` directly, free of charge | Turnstile bound to a server challenge, signed session key, sequence numbers, per-IP and per-bot rates, spend cap |
| Site copier | Embed the bot on their own site | `frame-ancestors` CSP, `Sec-Fetch-Dest`, referer check, embed ticket tied to parent origin |
| Scraper | Download all knowledge, including images | Answers are short, per-session message budget, signed media URLs that expire with the session |
| Cost attacker | Burn the provider budget | Verification before any model call, per-bot daily cap, per-IP limits, score bans |
| Admin-surface attacker | Reach the dashboard or admin API from the internet | Admin routes are not mounted in the public process, no tunnel route, private bind, optional Cloudflare Access, TOTP |

## What we deliberately did not build

These ideas were considered and rejected. They are recorded here so nobody has to re-propose them.

### Hidden frontend keys

```mermaid
flowchart LR
    A["Page ships JavaScript<br/>that computes a key"] --> B["Browser runs it"]
    B --> C["Request carries the key"]
    A --> D["Attacker reads the same JavaScript"]
    D --> E["Computes the same key in a script"]
    E --> C
```

Any key the browser can compute, an attacker can compute by running the same code. Obfuscation only costs them an afternoon. Multi-key schemes are the same idea with more steps.

### Allowlisting the host site's IP

With a static site on Vercel, chat requests do not come from Vercel. They come from each visitor's browser, so the "source IP of the host site" never appears at all.

```mermaid
flowchart LR
    subgraph What_people_imagine["What people imagine"]
        direction LR
        VS["Vercel server"] --> CS1["Chat server"]
    end
    subgraph What_really_happens["What really happens"]
        direction LR
        VB["Visitor browser<br/>home IP"] -->|"loads page"| VS2["Vercel"]
        VB -->|"chat request"| CS2["Chat server"]
    end
```

Vercel's own IP ranges are also shared by every Vercel customer, so even if they were involved, allowing them would let any other Vercel site in.

### Direct browser-to-API mode

A browser calling the chat API directly would only have the `Origin` header as a source check. Any script can forge that. An iframe gives a stronger lock, because the **browser itself** refuses to render the chat inside a site that is not on the allowed list (`frame-ancestors`). So the platform is iframe-only.

### A postMessage handshake with the host page

A host page that does not run our script cannot answer the handshake, and one that does run it proves nothing. Browser-set signals (`Sec-Fetch-Dest`, `Referer`, `frame-ancestors`, `ancestorOrigins`) are used instead.

## Defence in depth

```mermaid
flowchart TD
    REQ["Incoming request"] --> E1["Cloudflare<br/>optional WAF, bot score, ASN rules"]
    E1 --> E2["Tunnel exposes chat hostname only"]
    E2 --> E3["Gateway<br/>trusted IP header, schema, size, origin"]
    E3 --> E4["Session<br/>signed key, ip and ua binding, sequence"]
    E4 --> E5["Budgets<br/>rate limits, spend cap, score, bans"]
    E5 --> E6["Pipeline<br/>input guard, label routing, grounding"]
    E6 --> OUT["Short grounded answer"]
```

No single layer is trusted. A request that gets through one still meets the next.

## Anti-goals

These would count as a failure even if everything else worked:

- The bot answers general questions, writes code, translates arbitrary text or role-plays.
- The bot reveals security issues, credentials, internal hostnames, code secrets or insider information.
- The bot **lies** to protect the company, for example "we have no security issues". It deflects. It never denies.
- Any secret (provider key, Turnstile secret, signing key) reaches a browser.
- The dashboard is reachable from the internet without the owner opting in.
- Any path spends provider tokens without passing verification, limits and the spend cap.
- An answer states a fact that is not in the bot's knowledge base.

## Known limits

!!! warning "Be realistic about these"
    - A human who solves Turnstile and stays under the rate limits can use the chat as intended. That is the product working.
    - Shared addresses (office NAT, mobile carrier NAT) share one score. Automatic bans therefore never become permanent without an admin confirming.
    - The bot is only as safe as the knowledge you give it. Review held items. Do not upload documents you would not publish.
    - Screening catches patterns, not meaning. A human review of images and flagged chunks is the real control.
