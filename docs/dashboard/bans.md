# Bans

Everything about blocked addresses.

```mermaid
flowchart LR
    A["Bans page"] --> B["Active and past bans"]
    A --> C["Permanent review"]
    A --> D["Score history per address"]
    A --> E["Exempt list"]
    A --> F["Manual ban"]
```

## Active and past bans

| Column | Meaning |
|---|---|
| Network | The IP or CIDR (IPv6 shown as /64) |
| Scope | `install` (all bots) or `bot` |
| Kind | `temporary`, `manual`, `permanent` |
| Reason | Why |
| Starts, ends | Window. Open-ended for manual bans with no duration |
| Evidence | Links to the request rows that caused it |
| Flag | Marked for permanent review |

**Lift** ends a ban immediately.

## Permanent review

Addresses with three temporary bans in 30 days are flagged. Open each one, read the evidence rows, and choose:

- **Confirm permanent**: the ban kind becomes `permanent`.
- **Dismiss flag**: the 7-day ban runs out and nothing further happens automatically.

Think about whether the address could be shared (office, school, mobile carrier). When in doubt, dismiss.

## Score history

Click an address hash to see its current score and its last 200 security events, with the points each added.

## Manual ban

Enter an IP or CIDR, a reason, and an optional duration in hours (empty means until lifted). Optionally pick a single bot to scope it. The API refuses networks wider than /16 (IPv4) or /48 (IPv6), so one slip cannot ban a continent.

## Exempt list

Networks that are never scored or banned (for example your office). They are still logged and still rate-limited at a relaxed rate. Add a network with a note. Remove it when it is no longer needed.

!!! tip "Add yourself before testing"
    If you test abuse handling from your own network, put it on the exempt list first, or remember to lift your own ban.

## Related

[Scoring and bans](../concepts/scoring-and-bans.md), [Ban escalation](../flows/ban-escalation.md), [Gateway policy](../configuration/gateway-policy.md).
