# Privacy

Visitor IP addresses and chat logs are personal data under GDPR and similar laws. The platform keeps what it needs for abuse triage and nothing more, and keeps it for a bounded, configurable time.

## What is stored, and where

```mermaid
flowchart TD
    V["Visitor message"] --> PGR[("Postgres: requests table<br/>raw IP, country, message, reply")]
    V --> RH[("Redis<br/>keyed IP hash only")]
    V --> LOGS["Application logs<br/>no messages, no tokens"]
    PGR -->|"deleted after RETENTION_DAYS"| GONE["Deleted by the worker"]
    RH -->|"TTLs"| GONE
```

| Data | Where | How long |
|---|---|---|
| Visitor message and bot reply | `requests` table | `RETENTION_DAYS` (default 30) |
| Raw IP address and country | `requests` table | `RETENTION_DAYS` |
| Keyed IP hash and UA hash | Redis (sessions, scores, challenges) | TTLs, minutes to days |
| Conversation history for context | Redis, last K turns (message and reply text) | until the session ends |
| Ban evidence (linked request rows) | Postgres | while the ban is active |
| Provider, Turnstile and signing keys | Postgres sealed, or environment | until rotated |

## What is never stored

- Raw IPs in Redis. Keys use a keyed hash of the address.
- Visitor names or email addresses. The bot does not collect them. It points to your CTA links instead.
- Visitor messages in application logs. Messages exist only in the `requests` table.
- Tokens, keys or full request bodies in logs.
- Provider keys in the browser, the image or the repository.

## Notice to visitors

The widget shows the bot's **privacy notice** under the input box. Edit it per bot in the dashboard. Write what is true for your deployment: what is logged, for how long, and who to contact.

## Retention

The worker deletes request rows older than `RETENTION_DAYS` in batches, checking once an hour. Lower the value to keep less. The change applies on the next cleanup run. See [Retention](../operations/retention.md).

## Third parties

!!! warning "What leaves your server"
    - **LLM providers** receive the visitor's message, recent turns, and retrieved passages, so that they can answer. Choose providers whose data terms match your obligations.
    - **Cloudflare** sees all traffic to the chat hostname (tunnel, Turnstile, WAF).
    - Optional OpenTelemetry tracing excludes message content.

## Subject requests

Because rows are searchable by IP, session and text in the [Requests](../dashboard/requests.md) page, you can locate and, with direct SQL, delete a specific person's rows on request. There is no self-service export in 0.1.0.
