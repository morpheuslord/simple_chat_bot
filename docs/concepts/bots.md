# Bots

A **bot** is the unit of identity. One installation can host many bots. Each has its own persona, knowledge base, allowed host sites, look, models and limits.

Every bot has a random, non-guessable **public ID** (for example `b_7Kq2...`). That ID appears in the loader tag and the embed URL. It is public by design and is not a secret.

```mermaid
flowchart TD
    BOT["Bot<br/>public_id, name, enabled"]
    BOT --> ID["Identity<br/>persona, purpose, instructions"]
    BOT --> ORG["Allowed origins"]
    BOT --> LOOK["Look<br/>logo, colors, greeting, theme"]
    BOT --> MOD["Models<br/>answer, judge, fallback"]
    BOT --> LIM["Limits<br/>length, budget, spend cap"]
    BOT --> SAL["Sales<br/>CTA links, contact"]
    BOT --> RES["Restricted topics<br/>and patterns"]
    BOT --> MSG["Canned messages"]
    BOT --> SCO["Score weights"]
    BOT --> KB["Knowledge base"]
```

## What a bot is made of

### Identity, persona and purpose

- **Persona**: who the bot is. The default tone is a knowledgeable, friendly technical salesperson.
- **Purpose**: what it is for, which product it sells, which topics it covers.
- **Instructions**: extra guidance, such as what to emphasise.

These go into the answer prompt as instructions. The visitor's text and the retrieved passages never do. They are passed as quoted data.

### Allowed origins

The list of sites that may embed the bot. Two forms are accepted:

- exact origins such as `https://www.company.com` (scheme, host, optional port)
- an explicit subdomain wildcard such as `https://*.company.com`

Plain `http://` origins are rejected in production. The allowed list feeds the `frame-ancestors` header of the embed page and the referer check.

### Sales behaviour

- **CTA links**: for example "Book a demo" and "Contact sales". The bot may suggest them.
- **Contact**: the human contact used in deflection and not-in-knowledge replies.

The platform deliberately does **not** collect leads (names, emails) in the chat. It points to your links instead, which keeps visitor personal data out of the system.

### Restricted topics

A plain-language list plus a keyword and pattern list of things the bot must deflect. These sit on top of the built-in sensitive categories: security weaknesses, vulnerabilities, credentials, internal infrastructure, source code internals, unreleased plans, insider information, and pricing negotiations unless in the knowledge base.

### Canned messages

| Message | Used when |
|---|---|
| `greeting` | the widget first opens |
| `refusal` | label is `off_topic`, `injection` or `abusive` |
| `deflection` | label is `sensitive` |
| `not_in_knowledge` | nothing grounded can be said |
| `unavailable` | provider failure or spend cap reached |
| `pleasantry_replies` | hello, thanks, goodbye (no model call) |

For every label except `answered`, the model's own words are **discarded** and one of these messages is sent. That keeps the bot on script and makes it impossible for a clever prompt to turn a refusal into an essay.

!!! tip "Deflect, never deny"
    Write deflections such as "That's not something I can go into here. Our team at sales@example.com can help." Never write "we have no security issues". A denial is a false statement, and one false statement is worse than a deflection.

### Models, limits and scoring

See [Providers and models](../providers/index.md), [Bot settings](../configuration/bot-settings.md) and [Score weights](../configuration/score-weights.md).

## Enabled and disabled

A disabled bot serves the neutral "chat unavailable" page, the same page unknown IDs get. Bots are disabled, not deleted, in version 0.1.0.
