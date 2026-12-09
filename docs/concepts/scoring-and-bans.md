# Scoring and bans

Abuse is handled with a score per address, not with a single yes/no rule. Bad behaviour adds points. Points decay over time. Crossing a threshold changes what the address can do.

```mermaid
flowchart LR
    EV["Scoring event"] --> W["Add weight<br/>per-bot editable"]
    W --> SC["Score per address<br/>decays, half-life 1 h"]
    SC --> T1{"At or above 10"}
    T1 --> WARN["Warning text in widget"]
    SC --> T2{"At or above 20"}
    T2 --> THR["1 message per 30 s<br/>forced re-verify"]
    SC --> T3{"At or above 35"}
    T3 --> BAN["Temporary ban"]
```

## Events and default weights

| Event | Points |
|---|---|
| `off_topic` | 2 |
| `sensitive` (probing restricted topics) | 3 |
| `not_in_knowledge` | 0 |
| rate limit hit | 3 |
| failed verification or bad embed ticket | 4 |
| header or origin mismatch | 5 |
| protocol violation (schema, size, type) | 5 |
| `abusive` | 6 |
| `injection` | 8 |
| replay, bad sequence, tampered key or media signature | 10 |

The full table, with the matching `ScoringEvent` names, is on [Score weights](../configuration/score-weights.md).

## Decay

The score decays with a half-life (default 1 hour). A visitor who made one mistake an hour ago is at half the penalty. After a day it is effectively gone.

## Thresholds

Install-wide, because there is one score per address across all bots:

| Score | Effect |
|---|---|
| at or above 10 | A warning notice appears in the widget |
| at or above 20 | Throttled to one message per 30 seconds, and every session started before that moment must verify again |
| at or above 35 | Temporary ban |

## Ban escalation

Temporary bans escalate on repeat offences: 1 hour, then 24 hours, then 7 days (`ban_escalation_hours`, counted over the permanent-flag window). Automatic bans are install-wide, so they cover every bot.

Three temporary bans within 30 days **flag** the address for a permanent ban. A permanent ban never happens automatically. An admin confirms it. Until then, the 7-day ban applies. This protects shared addresses (office NAT, mobile carrier NAT) from being banned forever for one person's behaviour.

```mermaid
stateDiagram-v2
    [*] --> Clean
    Clean --> Scored: event adds points
    Scored --> Clean: score decays to 0
    Scored --> Warned: score 10 or more
    Warned --> Throttled: score 20 or more
    Throttled --> Banned1h: score 35 or more, first offence
    Banned1h --> Scored: ban ends
    Scored --> Banned24h: score 35 or more, second offence
    Banned24h --> Scored: ban ends
    Scored --> Banned7d: score 35 or more, third offence
    Banned7d --> FlaggedPermanent: third ban in 30 days
    FlaggedPermanent --> Permanent: admin confirms
    FlaggedPermanent --> Banned7d: admin dismisses flag
    Permanent --> [*]
```

The step-by-step version is on [Ban escalation](../flows/ban-escalation.md).

## Address handling

- IPv4 is scored and banned per address.
- IPv6 is scored and banned per **/64**, because a single home can hold billions of addresses.
- The **exempt list** (dashboard-managed IPs or CIDRs, for example your office network) is never scored or banned. It is still rate-limited at a relaxed rate and still logged.

## Where it is stored

- **Postgres** `bans`: durable, with reason, scope and links to the evidence rows in `requests`.
- **Redis**: a mirror for speed (one `bans` hash with a version counter, and an `exempt` set with its own version), rebuilt at startup. Each process keeps the parsed lists in memory and reloads them when the version moves.

## Manual control

Admins can ban or unban an IP or CIDR by hand, confirm or dismiss permanent flags, and manage exemptions. See [Bans dashboard](../dashboard/bans.md).
