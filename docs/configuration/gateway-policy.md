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

## Graded bans

These fields decide when a high score is allowed to become a ban. How they work together is explained on [Scoring and bans](../concepts/scoring-and-bans.md#how-a-ban-is-decided). The form and the stored policy use the same names.

| Field | Default | Meaning |
|---|---|---|
| `enforcement` | `enforce` | `enforce` bans when the score and the evidence both call for it. `monitor` bans nobody automatically: a ban that was due is written to the app log as a warning and the visitor stays throttled. |
| `soft_score_cap` | 30 | Soft signals (off topic, sensitive, not in the knowledge, sending too fast) can raise a score this far and no further (1 to 1000). Must be at or above `throttle_at`. Keep it below `ban_at`, or soft signals alone can reach the ban score. |
| `hard_points_for_ban` | 10 | Hard points (failed human checks, forged headers, protocol violations, tampering) needed inside the evidence window before a ban (1 to 1000). |
| `medium_events_for_ban` | 4 | Or this many medium events (abusive or prompt-injection messages) inside the window (1 to 100). |
| `signal_window_s` | 3600 | The evidence window in seconds: how far back hard and medium signals count (60 to 604800). |
| `trusted_after_replies` | 5 | Normal answered replies in the last 24 hours after which a visitor's address is trusted (1 to 1000). |
| `trusted_point_factor` | 0.5 | Soft and medium points for a trusted visitor are multiplied by this (0 to 1). Hard points always count in full. 0 means trusted visitors collect no soft or medium points at all. |

A ban needs both: a score at or above `ban_at`, and in the window either `hard_points_for_ban` hard points or `medium_events_for_ban` medium events. With the defaults and no trust credit, four tampered session keys in quick succession (40 points, all hard) ban, and so do five injection attempts (40 points, five medium events). Any number of off-topic questions does not: they stop at a score of 30.

## How the numbers interact

```mermaid
flowchart LR
    S["Score"] -->|"below 10"| N["Normal"]
    S -->|"10 to 19"| W["Warning notice"]
    S -->|"20 to 34"| T["1 message per 30 s<br/>plus re-verify"]
    S -->|"35 and up"| E{"Enough hard or<br/>medium evidence?"}
    E -->|no| T
    E -->|yes| B["Temporary ban<br/>1 h, 24 h, 168 h"]
    B -->|"3 bans in 30 days"| P["Flag for permanent review"]
```

Because the score decays with a half-life of 60 minutes, a single injection attempt (8 points) is down to 4 after an hour and nearly nothing after half a day. A burst of several hard or medium events in a few minutes is what gets an address banned; soft events alone stop at the soft cap. Policy changes apply within about 30 seconds, because the gateway caches the stored policy for that long.

## Tuning guidance

| You want | Change |
|---|---|
| Quicker bans for obvious abuse | Lower `ban_at` (for example 25) together with `soft_score_cap`, raise weights of `injection` and `abusive` per bot, or lower `medium_events_for_ban` |
| More forgiveness for confused users | Raise `warn_at` and `throttle_at`, shorten the half-life |
| Fewer bans of analysts and security testers | Raise `medium_events_for_ban`, or lower `trusted_point_factor` |
| To try new numbers without banning anyone | Set `enforcement` to `monitor`, watch the app log for `would ban`, then switch back |
| Less risk to shared addresses | Keep `permanent_flag_after` at 3 or higher. Permanent bans always need an admin anyway. |
| Longer first-ban punishment | Change the first entry in `ban_escalation_hours` |

!!! warning "Keep thresholds in order"
    `warn_at` at or below `throttle_at` at or below `ban_at`, and `soft_score_cap` at or above `throttle_at`. The dashboard checks this (the three thresholds strictly in order) and the API returns `422 validation_error` otherwise. Units: the dashboard form uses minutes and hours, the stored policy uses seconds. The admin API translates between them.

## Related settings (same page)

| Setting | Default | Notes |
|---|---|---|
| `answer_mode` | `single_pass` | See [Answer mode](answer-mode.md) |
| `test_spend_cap_usd` | 1.00 | Daily cap for playground and test-run spend, all bots together |
| `defaults.limits` | bot limit defaults | Applied to newly created bots |

The stored policy has more fields the form does not show. They keep their defaults and survive a save: embed ticket life 600 s, challenge life 120 s, session idle 600 s and absolute 1800 s, 5 challenges and 20 messages per 600 s window per address, an exempt-rate multiplier of 5, a 2048-byte body limit and a 5 s Turnstile timeout. The body limit and the Turnstile timeout are fixed at these defaults when the app starts and are not read from the stored policy.

Signing keys can be rotated on demand from the same page. They also rotate automatically every 24 hours. See [Key rotation](../operations/key-rotation.md).
