# Gateway policy

The install-wide scoring and ban policy. Stored in the `settings` table under the key `gateway_policy`, edited on the dashboard **Settings** page, applied without a restart.

## Fields and defaults

| Field | Default | Meaning |
|---|---|---|
| `score_half_life_minutes` | 60 | Time for a score to halve (1 to 10080 minutes). Stored as `score_half_life_s`. |
| `warn_at` | 10 | Score at which the widget shows a warning (1 to 1000). Stored as `warn_threshold`. |
| `throttle_at` | 20 | Score at which the address is throttled and must re-verify (1 to 1000). Stored as `throttle_threshold`. |
| `ban_at` | 35 | Score at which a temporary ban starts (1 to 1000). Stored as `ban_threshold`. |
| `throttle_seconds` | 30 | Minimum gap between messages while throttled, in seconds (1 to 3600). Stored as `throttled_message_interval_s`. |
| `ban_escalation_hours` | `[1, 24, 168]` | Duration in hours of the first, second and third (and later) temporary ban. 1 to 6 entries, each 1 to 8760. Stored in seconds as `ban_durations_s`. |
| `permanent_flag_after` | 3 | Temporary bans in the window that flag an address for permanent review (1 to 100). Stored as `permanent_flag_bans`. |
| `permanent_flag_window_days` | 30 | The window for counting temporary bans (1 to 365 days) |

## How the numbers interact

```mermaid
flowchart LR
    S["Score"] -->|"below 10"| N["Normal"]
    S -->|"10 to 19"| W["Warning notice"]
    S -->|"20 to 34"| T["1 message per 30 s<br/>plus re-verify"]
    S -->|"35 and up"| B["Temporary ban<br/>1 h, 24 h, 168 h"]
    B -->|"3 bans in 30 days"| P["Flag for permanent review"]
```

Because the score decays with a half-life of 60 minutes, a single injection attempt (8 points) is down to 4 after an hour and nearly nothing after half a day. A burst of several events in a few minutes is what gets an address banned. Policy changes apply within about 30 seconds, because the gateway caches the stored policy for that long.

## Tuning guidance

| You want | Change |
|---|---|
| Quicker bans for obvious abuse | Lower `ban_at` (for example 25), or raise weights of `injection` and `abusive` per bot |
| More forgiveness for confused users | Raise `warn_at` and `throttle_at`, shorten the half-life |
| Less risk to shared addresses | Keep `permanent_flag_after` at 3 or higher. Permanent bans always need an admin anyway. |
| Longer first-ban punishment | Change the first entry in `ban_escalation_hours` |

!!! warning "Keep thresholds in order"
    `warn_at` at or below `throttle_at` at or below `ban_at`. The dashboard validates this (strictly below) and the API returns `422 validation_error` otherwise. Units: the dashboard form uses minutes and hours, the stored policy uses seconds. The admin API translates between them.

## Related settings (same page)

| Setting | Default | Notes |
|---|---|---|
| `answer_mode` | `single_pass` | See [Answer mode](answer-mode.md) |
| `test_spend_cap_usd` | 1.00 | Daily cap for playground and test-run spend, all bots together |
| `defaults.limits` | bot limit defaults | Applied to newly created bots |

The stored policy has more fields the form does not show. They keep their defaults and survive a save: embed ticket life 600 s, challenge life 120 s, session idle 600 s and absolute 1800 s, 5 challenges and 20 messages per 600 s window per address, an exempt-rate multiplier of 5, a 2048-byte body limit and a 5 s Turnstile timeout. The body limit and the Turnstile timeout are fixed at these defaults when the app starts and are not read from the stored policy.

Signing keys can be rotated on demand from the same page. They also rotate automatically every 24 hours. See [Key rotation](../operations/key-rotation.md).
