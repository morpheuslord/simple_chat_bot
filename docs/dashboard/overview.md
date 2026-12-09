# Overview

The landing page. It answers: is the bot busy, is anyone attacking it, am I spending too much, and is anything waiting for me?

```mermaid
flowchart TB
    OV["Overview<br/>range 24h, 7d or 30d, optional bot filter"]
    OV --> CH["Requests over time<br/>stacked by label"]
    OV --> VB["Verifications and blocks<br/>per bucket"]
    OV --> TO["Totals<br/>messages, answered, deflected, blocked"]
    OV --> SP["Spend today vs cap<br/>per bot"]
    OV --> PE["Pending work<br/>held items, permanent reviews, failed sources"]
```

## Panels

| Panel | Shows | Useful for |
|---|---|---|
| Requests over time | Messages per hour (24h) or per day, split by label: `answered`, `not_in_knowledge`, `off_topic`, `sensitive`, `injection`, `abusive`, `pleasantry`, `unavailable` | Spotting abuse waves and unanswered demand |
| Verifications and blocks | Challenge verifications and blocked requests per bucket | Seeing bots hitting Turnstile |
| Totals | Messages, answered, deflected, blocked, verifications | Quick health |
| Spend | Today's spend per bot against its daily cap | Catching runaway cost |
| Pending | Held review items, bans flagged for permanent review, failed sources | Your to-do list |

## What to look for

- **Many `not_in_knowledge`:** real visitors ask things you have not documented. Add knowledge. See [Writing good knowledge](../knowledge/writing-knowledge.md).
- **Many `off_topic` or `injection`:** someone is using the bot as a free model. Check [Requests](requests.md) and [Bans](bans.md).
- **Spend near the cap before midday:** raise the cap deliberately, or find out why.
- **A growing "pending" list:** held items stay invisible to the bot until you review them.

## Filters

`range` is `24h`, `7d` or `30d`. Optionally restrict to one bot. The 24h view is hourly, the others are daily.
