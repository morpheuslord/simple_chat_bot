# Requests

A searchable log of every chat message and every security event. This is the main tool for understanding what visitors do and what the bot did about it.

## The row

| Column | Meaning |
|---|---|
| Time | When it happened (UTC) |
| Bot | Which bot |
| IP and country | Raw IP (kept for triage under retention) and `CF-IPCountry` |
| Session | Session id |
| Kind | `chat` or `security` |
| Message | What the visitor typed |
| Label | `answered`, `not_in_knowledge`, `off_topic`, `sensitive`, `injection`, `abusive`, `pleasantry`, `unavailable` |
| Language | Detected reply language |
| Score change | Points this row added |
| Outcome | `answered`, `refused`, `deflected`, `blocked` and similar |
| Reply | What was sent |

## The detail view

```mermaid
flowchart TD
    R["Request detail"] --> A["Message and reply"]
    R --> B["Retrieval<br/>queries, passages, scores"]
    R --> C["Citations<br/>passages and images shown"]
    R --> D["Checks<br/>grounding result, judge verdict"]
    R --> E["Usage per stage<br/>model, tokens, requests, cost, latency"]
    R --> F["Totals"]
```

## Filters

Bot, kind, label, event, event prefix, outcome, exact IP, IP hash, session, country, text search in message or reply, date range, and minimum score change. Newest first, paginated.

## Common searches

| Question | Filter |
|---|---|
| What are people asking that I cannot answer? | label = `not_in_knowledge` |
| Who is attacking? | `min_score_delta` = 5, or label = `injection` |
| What did one visitor do? | session or IP hash |
| What changed in the dashboard? | kind = `security`, event prefix `admin.` |
| Which messages cost the most? | sort the detail by totals (or use [Cost analysis](cost-analysis.md)) |

## Security rows

Not every row is a chat message. A `security` row records an event on its own, for example a failed verification, a header mismatch, a ban imposed, or an admin action. They carry the score they added and a `details` object.

## Privacy

This page shows personal data (IPs and message text). It is protected by admin login and TOTP. Rows disappear after `RETENTION_DAYS`. See [Privacy](../concepts/privacy.md).
