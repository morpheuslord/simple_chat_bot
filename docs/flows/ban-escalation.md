# Ban escalation

From the first suspicious message to a permanent ban, step by step.

## State view

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> Warned: score 10 or more
    Warned --> Normal: score decays below 10
    Warned --> Throttled: score 20 or more
    Throttled --> Warned: score decays below 20
    Throttled --> TempBan: score 35 or more
    Warned --> TempBan: score jumps to 35 or more
    Normal --> TempBan: score jumps to 35 or more
    TempBan --> Normal: ban ends
    TempBan --> Flagged: third temporary ban in 30 days
    Flagged --> SevenDay: until an admin decides
    SevenDay --> Permanent: admin confirms
    SevenDay --> Normal: admin dismisses flag, ban expires
    Normal --> ManualBan: admin bans an IP or CIDR
    ManualBan --> Normal: admin lifts
    Permanent --> Normal: admin lifts
```

## Event handling sequence

```mermaid
sequenceDiagram
    autonumber
    participant X as Pipeline or gateway
    participant AG as AbuseGuard
    participant R as Redis
    participant BS as BanService
    participant DB as Postgres
    X->>AG: record(event, identity, bot)
    AG->>AG: Skip if address is exempt
    AG->>R: Decay score, add weight (bot weights or defaults)
    X->>DB: Gateway writes a security row in requests (score_delta)
    alt score under 10
        AG-->>X: ok
    else 10 to 19
        AG-->>X: notice warning
    else 20 to 34
        AG->>R: Stamp reverify_after for this address
        AG-->>X: throttle 1 per 30 s, force re-verify
    else 35 or more
        AG->>BS: impose_temporary(identity, evidence)
        BS->>DB: Count recent temporary bans (30 days)
        BS->>DB: Insert ban (1 h, 24 h, or 7 d by count)
        BS->>R: Add the ban to the bans hash, bump the version counter
        opt third ban in 30 days
            BS->>DB: flagged_for_permanent = true
        end
        AG-->>X: blocked
    end
```

## Duration ladder

| Temporary ban in 30 days | Duration |
|---|---|
| First | 1 hour |
| Second | 24 hours |
| Third and later | 7 days, **and** flagged for a permanent ban |

These come from `ban_escalation_hours` (default `[1, 24, 168]`), `permanent_flag_after` (3) and `permanent_flag_window_days` (30) in the [gateway policy](../configuration/gateway-policy.md).

## Permanent ban review

```mermaid
flowchart LR
    F["Flagged ban<br/>7-day ban in force"] --> Q["Dashboard: permanent review list"]
    Q --> E["Admin reads evidence<br/>linked request rows"]
    E --> C{"Decision"}
    C -->|confirm| P["Kind becomes permanent"]
    C -->|dismiss flag| D["Ban runs out normally"]
```

Why a human decides: an office or a mobile carrier can put many people behind one address. An automatic permanent ban could lock out an entire company. Evidence rows are kept while the ban is active.

## Scope

By default a ban is **install-wide**, because the score is one per address across all bots. A manual ban can be scoped to a single bot.

## Manual bans

Admins can ban any IP or CIDR from the dashboard. The admin API refuses networks wider than /16 (IPv4) or /48 (IPv6). A manual ban can have a duration or last until lifted. Lifting a ban also clears that address's score, so it starts clean instead of being banned again by the old score. Ending on its own does not clear it: the score just keeps decaying.

## Exempt addresses

Exempt networks skip scoring and bans. They are still logged and still rate-limited at a relaxed rate (five times the normal limits). Add your office network there so nobody from your own company triggers a ban while testing.

## What a banned visitor sees

The embed page shows "chat unavailable" and `/v1/*` returns `403 blocked` (with a `Retry-After` for temporary bans). Neither explains why.
