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
| Admin-surface attacker | Reach the dashboard or admin API from the internet | Admin routes are not mounted in the public process, no tunnel route, private bind, optional Cloudflare Access, TOTP (optional per user unless required; see below) |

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

## Diagrams in the chat iframe

Answers may carry Mermaid diagrams, and answers are model output that a poisoned document or a clever visitor can steer. So the widget treats a diagram as hostile input:

- **Only when allowed.** The bot's `diagrams` setting reaches the widget in `scb-config`; when off, blocks are shown as text and mermaid is never loaded.
- **Source checks first.** Before mermaid sees anything, the widget refuses `%%` comments and `%%{init}%%` directives, YAML front matter, `click`/`call`/`link`/`style`/`classDef`/`linkStyle`/`class` statements, HTML tags, URLs of any scheme, `javascript:`/`data:`/`vbscript:`, `href`/`src`, `url(`, `@{...}` shape options (which can name images), icon prefixes, KaTeX `$$` and control characters. Only `flowchart`/`graph`, `sequenceDiagram` and `stateDiagram(-v2)` are drawn, with caps of 2000 characters, 40 lines and 40 edges, and at most three diagrams per message.
- **Strict mermaid.** `securityLevel: "strict"`, `htmlLabels: false` (labels are SVG text, never HTML), `suppressErrorRendering`, `maxTextSize`/`maxEdges` limits, and every config key locked through `secure`. Each drawing has a 6 second timeout.
- **The SVG is rebuilt, not inserted.** Mermaid's markup is parsed as inert XML (`DOMParser`, no DTDs) and copied node by node into the page: only plain drawing elements (`svg`, `g`, `path`, `rect`, `text`, `marker` and similar) and presentation attributes survive. Scripts, `foreignObject`, `a`, `image`, `use`, animation elements, event handlers, `href`s and any `url()` that is not a local `#id` are dropped. `innerHTML` is never used.
- **No CSP loosening.** The embed page CSP is unchanged: no `'unsafe-inline'`, no `'unsafe-eval'`. Mermaid's `<style>` is not inserted; its rules go through a constructed stylesheet (CSSOM, which CSP does not govern), keeping only rules scoped to that drawing's own `#id` and free of external `url()`. Inline `style` attributes are applied through the CSSOM after the same checks. While mermaid measures labels off-screen, the browser blocks the inline styles it adds there and logs CSP notices in the console; that is expected and harmless.
- **Same-origin code only.** Mermaid ships inside the widget build as hash-named chunks served from `/static/widget/`, loaded on the first diagram, so `script-src 'self'` already covers it. No CDN.
- **Fallback is text.** Any refusal, parse error, timeout, load failure or odd SVG leaves the source on screen as an escaped code block. Each drawing also has a "View as text" disclosure and an `aria-label` listing its labels.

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
    - Shared addresses (office NAT, mobile carrier NAT) share one score. Automatic bans therefore need hard or repeated medium evidence, cover only one bot, and never become permanent without an admin confirming.
    - The bot is only as safe as the knowledge you give it. Review held items. Do not upload documents you would not publish.
    - Screening catches patterns, not meaning. A human review of images and flagged chunks is the real control.

## Optional two-factor on the dashboard

Two-factor sign-in is optional by default: a user without it can skip enrolling at login. That is a real trade-off. Without two-factor, a leaked, reused or guessed password is enough to get into the dashboard with all of that user's access. The login throttle slows guessing but does not help against a password that is already known.

What limits the damage:

- Anyone who has enrolled is always asked for the code; skipping is checked on the server at the moment of the skip and is never possible once enrolled.
- Managers can require two-factor per user, and **Require two-factor for every user** under Settings requires it for everyone and signs out everyone who has not enrolled.
- Turning two-factor off yourself needs a current code and is refused while it is required for you.

Recommendation: keep the dashboard on the LAN or behind Cloudflare Access, and switch on **Require two-factor for every user** whenever the dashboard is reachable from beyond the LAN.
