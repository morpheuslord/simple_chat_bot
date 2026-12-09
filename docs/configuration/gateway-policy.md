# Gateway policy

The install-wide scoring and ban policy. Stored in the `settings` table under the key `gateway_policy`, edited on the dashboard **Settings** page, applied without a restart.

## Fields and defaults

| Field | Default | Meaning |
|---|---|---|
| `score_half_life_minutes` | 60 | Time for a score to halve |
| `warn_at` | 10 | Score at which the widget shows a warning |
| `throttle_at` | 20 | Score at which the address is throttled and must re-verify |
| `ban_at` | 35 | Score at which a temporary ban starts |
| `throttle_seconds` | 30 | Minimum gap between messages while throttled |
| `ban_escalation_hours` | `[1, 24, 168]` | Duration of the first, second and third (and later) temporary ban |
| `permanent_flag_after` | 3 | Temporary bans in the window that flag an address for permanent review |
| `permanent_flag_window_days` | 30 | The window for counting temporary bans |

## How the numbers interact

```mermaid
flowchart LR
    S["Score"] -->|"below 10"| N["Normal"]
    S -->|"10 to 19"| W["Warning notice"]
    S -->|"20 to 34"| T["1 message per 30 s<br/>plus re-verify"]
    S -->|"35 and up"| B["Temporary ban<br/>1 h, 24 h, 168 h"]
    B -->|"3 bans in 30 days"| P["Flag for permanent review"]
```

Because the score decays with a half-life of 60 minutes, a single injection attempt (8 points) is down to 4 after an hour and nearly nothing after half a day. A burst of several events in a few minutes is what gets an address banned.

## Tuning guidance

| You want | Change |
|---|---|
| Quicker bans for obvious abuse | Lower `ban_at` (for example 25), or raise weights of `injection` and `abusive` per bot |
| More forgiveness for confused users | Raise `warn_at` and `throttle_at`, shorten the half-life |
| Less risk to shared addresses | Keep `permanent_flag_after` at 3 or higher. Permanent bans always need an admin anyway. |
| Longer first-ban punishment | Change the first entry in `ban_escalation_hours` |

!!! warning "Keep thresholds in order"
    `warn_at` below `throttle_at` below `ban_at`. The dashboard validates this and the API returns `422` otherwise.

## Related settings (same page)

| Setting | Default | Notes |
|---|---|---|
| `answer_mode` | `single_pass` | See [Answer mode](answer-mode.md) |
| `test_spend_cap_usd` | install-defined | Daily cap for playground and test-set spend |
| `defaults.limits` | bot limit defaults | Applied to newly created bots |

Signing keys can be rotated on demand from the same page. They also rotate automatically every 24 hours. See [Key rotation](../operations/key-rotation.md).
