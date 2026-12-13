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
    T3 --> BAN["Temporary ban<br/>only with enough evidence"]
```

## Events and default weights

| Event | Points | Strength |
|---|---|---|
| `off_topic` | 2 | soft |
| `sensitive` (probing restricted topics) | 3 | soft |
| `not_in_knowledge` | 0 | soft |
| rate limit hit | 3 | soft |
| failed verification or bad embed ticket | 4 | hard |
| header or origin mismatch | 5 | hard |
| protocol violation (schema, size, type) | 5 | hard |
| `abusive` | 6 | medium |
| `injection` | 8 | medium |
| replay, bad sequence, tampered key or media signature | 10 | hard |

The full table, with the matching `ScoringEvent` names, is on [Score weights](../configuration/score-weights.md).

## Decay

The score decays with a half-life (default 1 hour). A visitor who made one mistake an hour ago is at half the penalty. After a day it is effectively gone.

## Thresholds

Install-wide, because there is one score per address across all bots:

| Score | Effect |
|---|---|
| at or above 10 | A warning notice appears in the widget |
| at or above 20 | Throttled to one message per 30 seconds, and every session started before that moment must verify again |
| at or above 35 | Temporary ban, but only with enough evidence (see below) |

## How a ban is decided

A high score alone does not ban. Analysts, researchers and curious visitors ask off-topic or sensitive questions all the time, and a whole office can sit behind one address. So every event also has a strength, and a ban needs evidence of the right strength.

| Strength | Events | What it can do on its own |
|---|---|---|
| soft | `off_topic`, `sensitive`, `not_in_knowledge`, rate limit hit | Warn and throttle, never ban |
| medium | `abusive`, `injection` | Ban only when repeated |
| hard | failed verification, header or origin mismatch, protocol violation, tampering | Ban |

Every event that adds points is kept for a while as a signal: what happened, its strength, the points it added and when.

1. **Trust credit.** A visitor whose address got at least 5 normal answers in the last 24 hours is trusted. Soft and medium points for a trusted visitor are halved. Hard points always count in full.
2. **Soft cap.** Soft points can raise the score up to 30 and no further. That is past the throttle threshold, so a visitor who keeps asking off-topic questions is slowed down and asked to verify again, but 30 stays below the ban threshold of 35.
3. **Evidence for a ban.** When the score reaches 35, the address is banned only if, within the last hour, it collected at least 10 hard points or at least 4 medium events. Without that evidence it is held at throttled.
4. **Scope.** An automatic ban covers the bot the visitor was using. An event with no bot (for example a bad embed ticket for an unknown bot) bans install-wide.

```mermaid
flowchart TD
    EV["Event"] --> TR{"Trusted visitor?<br/>5 normal answers in 24 h"}
    TR -->|"yes, soft or medium"| HALF["Points x 0.5"]
    TR -->|"no, or hard"| FULL["Full points"]
    HALF --> CAP{"Soft?"}
    FULL --> CAP
    CAP -->|yes| C30["Add up to a score of 30"]
    CAP -->|no| ADD["Add all points"]
    C30 --> SC["Score"]
    ADD --> SC
    SC --> B{"35 or more?"}
    B -->|no| ST["Warn or throttle"]
    B -->|yes| EVD{"In the last hour:<br/>10 hard points or<br/>4 medium events?"}
    EVD -->|no| HELD["Held at throttled"]
    EVD -->|yes| MODE{"Monitor mode?"}
    MODE -->|yes| LOG["Logged as would-ban,<br/>held at throttled"]
    MODE -->|no| BAN["Temporary ban for this bot"]
```

All these numbers are settings. See [Gateway policy](../configuration/gateway-policy.md#graded-bans).

### Monitor mode

With `enforcement` set to `monitor`, nobody is banned automatically. When a ban would have happened, the gateway writes a warning to the app log with the address hash and a summary of the signals (`monitor mode: would ban network ...`) and keeps the visitor throttled. Use it after changing weights or thresholds, to see who would be banned before you turn bans on. Manual bans still work in monitor mode.

## Ban escalation

Temporary bans escalate on repeat offences: 1 hour, then 24 hours, then 7 days (`ban_escalation_hours`, counted over the permanent-flag window). Bans lifted as a mistake do not count.

Three temporary bans within 30 days **flag** the address for a permanent ban. A permanent ban never happens automatically. An admin confirms it. Until then, the 7-day ban applies. This protects shared addresses (office NAT, mobile carrier NAT) from being banned forever for one person's behaviour.

```mermaid
stateDiagram-v2
    [*] --> Clean
    Clean --> Scored: event adds points
    Scored --> Clean: score decays to 0
    Scored --> Warned: score 10 or more
    Warned --> Throttled: score 20 or more
    Throttled --> Throttled: score 35 or more without evidence
    Throttled --> Banned1h: score 35 or more with evidence, first offence
    Banned1h --> Scored: ban ends
    Scored --> Banned24h: second offence
    Banned24h --> Scored: ban ends
    Scored --> Banned7d: third offence
    Banned7d --> FlaggedPermanent: third ban in 30 days
    FlaggedPermanent --> Permanent: admin confirms
    FlaggedPermanent --> Banned7d: admin dismisses flag
    Permanent --> [*]
```

The step-by-step version is on [Ban escalation](../flows/ban-escalation.md).

## Reference codes and mistaken bans

Every ban has a short reference such as `B-1A2B3C4D`. A banned visitor sees it in the widget, together with when they can try again, and can quote it to the site owner. The same code is on the [Bans page](../dashboard/bans.md).

When a ban was wrong, lift it with **Lift — it was a mistake** and an optional note. That:

- ends the ban at once,
- clears the address's score, its signals and the forced re-verify, so the old evidence cannot ban it again,
- marks the ban as a false positive, so it no longer counts towards longer bans or the permanent-ban flag.

The address keeps its count of normal answers, so it stays trusted if it was. A plain **Lift** ends the ban and clears the score, but the ban still counts towards escalation.

## Address handling

- IPv4 is scored and banned per address.
- IPv6 is scored and banned per **/64**, because a single home can hold billions of addresses.
- The **exempt list** (dashboard-managed IPs or CIDRs, for example your office network) is never scored or banned. It is still rate-limited at a relaxed rate and still logged.

## Where it is stored

- **Postgres** `bans`: durable, with reason, scope, the signals that led to it, links to the evidence rows in `requests`, and whether it was lifted as a mistake.
- **Redis**: the score, the recent signals (the newest 50 within the evidence window) and the count of normal answers in the last 24 hours, per address. These are disposable: if Redis is wiped they start again from zero.
- **Redis** also holds a mirror of the bans for speed (one `bans` hash with a version counter, and an `exempt` set with its own version), rebuilt at startup. Each process keeps the parsed lists in memory and reloads them when the version moves.

## Manual control

Admins can ban or unban an IP or CIDR by hand, confirm or dismiss permanent flags, and manage exemptions. See [Bans dashboard](../dashboard/bans.md).
