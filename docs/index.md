# Simple Chat Bot

**Version 1.0.0.** A self-hosted website chatbot that answers *only* from the documents and pages you give it, speaks like a friendly technical salesperson, and protects itself without keeping a single secret on the host website.

## Why this exists

Off-the-shelf website chatbots wander into general knowledge, make things up, and charge per seat. Simple Chat Bot is built for the opposite job:

- **It is source-locked.** Every answer must be backed by passages from the bot's own knowledge base. Anything else gets a polite "I don't have that information" with a link to a human.
- **It is cheap to run.** One model call per visitor message on the normal path, thinking turned off, and a daily spend cap per bot. Use the cheapest model from any provider.
- **It cannot be used as a free ChatGPT.** Off-topic and manipulation attempts are refused, scored, and escalate into bans.
- **It runs on your hardware.** Pull prebuilt images from GitHub Container Registry, start them with `docker compose`, and expose only the chat hostname through a Cloudflare Tunnel. The dashboard stays on your network, or on its own domain through a second tunnel if you turn on the remote console.

The first deployment this was designed for: a static site on Vercel with no backend and nowhere safe to keep a key. The chat bubble is one `<script>` tag. All the protection lives on the server.

## What you get

<div class="grid cards" markdown>

- **Multiple bots**

    Each bot has its own persona, knowledge base, allowed host sites, look, models and limits. See [Bots](concepts/bots.md).

- **Three-layer protection**

    A browser-enforced source lock, Cloudflare Turnstile bound to a server challenge, and short-lived signed session keys. See [The three layers](concepts/three-layers.md).

- **Grounded answers**

    A cheap embedding comparison checks every answer against the passages it cites. A judge model runs only when something looks wrong. See [Grounding check](concepts/grounding-check.md).

- **Serious ingestion**

    PDF, Word, PowerPoint, Excel, CSV, Markdown, HTML, images and web crawls, with OCR, figure extraction and a review queue for sensitive material. See [Knowledge guide](knowledge/index.md).

- **Abuse handling**

    Per-address scoring with decay, escalating bans, IPv6 grouping, exempt networks and manual bans. See [Scoring and bans](concepts/scoring-and-bans.md).

- **A private dashboard**

    Bots, knowledge, request log, bans, model playground, test sets, cost analysis and a cost calculator. See [Dashboard](dashboard/index.md).

</div>

## Architecture at a glance

```mermaid
flowchart LR
    V["Visitor browser"] -->|"loads loader.js"| CF["Cloudflare<br/>Turnstile + optional WAF"]
    CF -->|"named tunnel<br/>chat.your-domain only"| CD["cloudflared"]
    CD --> PUB["api-public :8080"]
    PUB --> R[("Redis")]
    PUB --> PG[("Postgres + pgvector")]
    PUB -->|"outbound HTTPS"| LLM["LLM providers"]
    W["worker<br/>ingestion, crawls, retention"] --> PG
    W --> R
    W --> M[("media folder")]
    PUB --> M
    ADM["admin (you)"] -->|"localhost or LAN"| DASH["dashboard nginx + React"]
    DASH -->|"proxy /api"| API["api-admin :8081"]
    API --> PG
    API --> R
    API --> M
```

Read the full picture in [Architecture](architecture/index.md).

## How a message travels

```mermaid
flowchart TD
    A["Visitor types a message"] --> B["Gateway checks<br/>origin, session, sequence, bans, rates"]
    B --> C["Input guard<br/>no model call"]
    C --> D{"Pleasantry?"}
    D -->|yes| E["Canned reply"]
    D -->|no| F["Retrieve approved passages<br/>vector + full text"]
    F --> G["One model call<br/>label + answer + citations"]
    G --> H{"Label"}
    H -->|answered| I["Grounding check"]
    H -->|other| J["Configured message<br/>model text discarded"]
    I -->|clean| K["Send answer"]
    I -->|flagged| L["Judge model"]
    L --> K
```

Details are in [Answer pipeline](flows/answer-pipeline.md).

## Where to start

| You are | Start here |
|---|---|
| Deploying it for the first time | [Getting started](getting-started/index.md) |
| Curious why it is built this way | [Concepts](concepts/index.md) and the [threat model](concepts/threat-model.md) |
| Tuning cost and answer quality | [Providers and models](providers/index.md), [Cost analysis](dashboard/cost-analysis.md) |
| Running it day to day | [Operations](operations.md) |
| Changing the code | [Development](development/index.md) |
| Calling the HTTP APIs | [API reference](api/index.md) |

## Project facts

| | |
|---|---|
| Version | 1.0.0 |
| Language | Python 3.12+ backend, TypeScript widget and dashboard |
| Data | Postgres 17 with pgvector, Redis 8 |
| Model layer | Pydantic AI, using each provider's native API |
| Images | `ghcr.io/morpheuslord/simple-chat-bot-api`, `-worker`, `-dashboard` (amd64 and arm64) |
| Source | [github.com/morpheuslord/simple_chat_bot](https://github.com/morpheuslord/simple_chat_bot) |
