# Bans

Everything about blocked addresses.

```mermaid
flowchart LR
    A["Bans page"] --> B["Active and past bans"]
    A --> C["Permanent review"]
    A --> D["Score history per address"]
    A --> E["Exempt list"]
    A --> F["Manual ban"]
    B --> G["Lift, or lift as a mistake"]
```

## Active and past bans

| Column | Meaning |
|---|---|
| Reference | The ban's short code, such as `B-1A2B3C4D`. A banned visitor sees the same code in the widget and can quote it to you. |
| Address | The IP or CIDR (IPv6 shown as /64) |
| Type | Temporary, manual or permanent, with a **Flagged** mark when it waits for permanent review |
| Why | The event that triggered it and a summary of the signals (hard points, medium events, soft points). Open it to see each signal: what happened, its strength, the points it added and when, and how many linked requests are in the Requests log. Manual bans say "Banned by hand". |
| Started, ends | Window. "When you lift it" for manual bans with no duration. Past bans show when they were lifted, and lifted-as-a-mistake bans carry a mark and the note. |

**Lift** ends a ban immediately and clears the address's score.

**Lift — it was a mistake** is for a ban that should never have happened, for example a researcher or a shared office address. Add an optional note (up to 500 characters) for whoever reads it later. It ends the ban, clears the score, the signals and the forced re-verify, and keeps the ban out of the count for longer bans and the permanent-ban flag. The ban stays in the past list, marked as lifted as a mistake.

If a visitor writes to you with a reference, find it in the Reference column. If you agree it was a mistake, use **Lift — it was a mistake**.

## Permanent review

Addresses with three temporary bans in 30 days are flagged. Open each one, read the signals and evidence, and choose:

- **Make permanent**: the ban kind becomes `permanent`.
- **Dismiss flag**: the 7-day ban runs out and nothing further happens automatically.
- **Lift — it was a mistake**: the ban ends now and stops counting, as above.

Think about whether the address could be shared (office, school, mobile carrier). When in doubt, dismiss.

## Score history

Paste an address hash (copy it from a request in the Requests log) to see why the address stands where it does:

| Readout | Meaning |
|---|---|
| Current score | The live, decayed score |
| State | Clear, warning, throttled or ban. A score past the ban threshold without enough evidence shows as throttled. |
| Hard points, medium events | Evidence inside the evidence window (one hour by default). A ban needs 10 hard points or 4 medium events. |
| Good replies, trusted | Normal answers in the last 24 hours, and whether that makes the address trusted (5 by default) |
| Signals | Each recent signal with its time, what happened, its strength and its points |

Below that is the request history: the stored security events that added to the score, newest first.

## Manual ban

Enter an IP or CIDR, a reason, and an optional duration in hours (empty means until lifted). Optionally pick a single bot to scope it. The API refuses networks wider than /16 (IPv4) or /48 (IPv6), so one slip cannot ban a continent.

## Exempt list

Networks that are never scored or banned (for example your office). They are still logged and still rate-limited at a relaxed rate. Add a network with a note. Remove it when it is no longer needed.

!!! tip "Add yourself before testing"
    If you test abuse handling from your own network, put it on the exempt list first, or remember to lift your own ban.

## Related

[Scoring and bans](../concepts/scoring-and-bans.md), [Ban escalation](../flows/ban-escalation.md), [Gateway policy](../configuration/gateway-policy.md).

!!! tip "Trying new numbers"
    Set enforcement to "Monitor only" on the Settings page to see who would be banned without banning anyone. Would-be bans go to the app log as warnings.
