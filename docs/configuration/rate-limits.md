# Rate limits

Several independent limits protect the public API. Any of them can answer `429 slow_down`.

```mermaid
flowchart TD
    M["Chat message"] --> A{"Per session<br/>budget"}
    A --> B{"Per address<br/>20 per 10 min"}
    B --> C{"Per bot<br/>60 per minute"}
    C --> D{"Per bot<br/>daily spend cap"}
    D --> OK["Pipeline"]
    CH["Challenge"] --> E{"Per address<br/>5 per 10 min"}
```

| Limit | Default | Scope | Where to change | On exceed |
|---|---|---|---|---|
| Messages per session | 10 | one session | bot `limits.messages_per_session` | `401 reverify` |
| Messages per address | 20 per 10 minutes | one address (IPv6 per /64) | stored gateway policy (`messages_per_window`, `message_window_s`), not on the Settings form | `429 slow_down`, score 3 |
| Challenges per address | 5 per 10 minutes | one address | stored gateway policy (`challenges_per_window`, `challenge_window_s`), not on the Settings form | `429 slow_down`, score 3 |
| Messages per bot | 60 per minute | whole bot | bot `limits.bot_messages_per_minute` | `429 slow_down`, no score (not the visitor's fault) |
| Daily spend per bot | 2.00 USD | whole bot, UTC day | bot `limits.daily_spend_cap_usd` | `200` with the bot's `unavailable` message until the next UTC day |
| Test spend | 1.00 USD per UTC day | playground and test runs, all bots | Settings `test_spend_cap_usd` | `429 test_cap_reached` in the admin API |
| Throttle | 1 per 30 s | address with score of 20 or more | gateway policy `throttle_seconds` | `429 slow_down`, score 3 |
| Admin login | 5 per email+IP, 20 per IP, per 15 minutes | login | built in | `429 rate_limited` |
| Message size | 500 characters (bot), 2 KB body | request | bot `limits.max_message_chars`. The body limit is fixed. | `400 bad_request`, score 5 |

## Exempt addresses

Addresses on the exempt list are still rate-limited, at five times the normal per-address limits, and still logged. They are never scored or banned.

## Spend cap details

- The cap is per bot, per UTC day.
- Spend comes from recorded usage, priced from the price table and then the built-in catalog. A model in neither counts as 0, so always price custom and local models.
- Once reached, the bot answers with its `unavailable` message (HTTP `200`, label `unavailable`) until 00:00 UTC.
- The counter lives in Redis (micro-dollars) and is rebuilt from the usage rows if Redis loses it.
- Test spend never counts toward the cap. It has its own.

## Choosing numbers

```mermaid
flowchart LR
    T["Expected traffic"] --> D["conversations per day"]
    D --> C["x messages per conversation"]
    C --> P["x cost per message"]
    P --> CAP["daily cap = 2 to 3 times expected"]
```

Use the [Cost analysis calculator](../dashboard/cost-analysis.md#calculator) to estimate cost per message, then set the cap two or three times above your expected daily spend so normal spikes do not trip it but a runaway does.
