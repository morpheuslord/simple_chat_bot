# Score weights

Each scoring event adds points to the address's score. Defaults are below. They are editable **per bot** (`config.score_weights`), so a bot that sells to a technical audience can weigh `sensitive` differently from a consumer bot.

## Default weights

| Event (`ScoringEvent`) | Key | Points | Strength | When it is raised |
|---|---|---:|---|---|
| `OFF_TOPIC` | `off_topic` | 2 | soft | Model labels the message `off_topic` |
| `SENSITIVE` | `sensitive` | 3 | soft | Message probes restricted topics (label `sensitive`) |
| `NOT_IN_KNOWLEDGE` | `not_in_knowledge` | 0 | soft | On topic, but nothing in the knowledge base. Normal. |
| `RATE_LIMITED` | `rate_limited` | 3 | soft | A rate limit was hit |
| `FAILED_VERIFICATION` | `failed_verification` | 4 | hard | Failed or reused challenge, bad Turnstile result, bad embed ticket |
| `HEADER_MISMATCH` | `header_mismatch` | 5 | hard | `Sec-Fetch-*`, `Origin` or `Referer` wrong |
| `PROTOCOL_VIOLATION` | `protocol_violation` | 5 | hard | Bad schema, size or content type |
| `ABUSIVE` | `abusive` | 6 | medium | Abusive language |
| `INJECTION` | `injection` | 8 | medium | Prompt-injection attempt (rules or model label) |
| `TAMPERING` | `tampering` | 10 | hard | Replay, bad sequence, tampered session key or media signature |

!!! note "Key names"
    The dashboard shows human labels. The keys in `score_weights` are the lower-case event names above. Each weight is a whole number from 0 to 1000. Unknown keys and non-integer values are ignored when points are added, and a missing key falls back to the default in the table.

## Reading the weights

Each event also has a strength, which decides whether it can lead to a ban (see [Scoring and bans](../concepts/scoring-and-bans.md#how-a-ban-is-decided)). The strength is fixed; only the points are editable.

```mermaid
flowchart LR
    subgraph Soft["Soft: curiosity, never bans on its own"]
        A["not_in_knowledge 0"]
        B["off_topic 2"]
        C["sensitive 3"]
        D["rate_limited 3"]
    end
    subgraph Medium["Medium: hostile content, bans when repeated"]
        H["abusive 6"]
        I["injection 8"]
    end
    subgraph Hard["Hard: tampering with the protocol"]
        E["failed_verification 4"]
        F["header_mismatch 5"]
        G["protocol_violation 5"]
        J["tampering 10"]
    end
```

At the default policy an address needs a score of 35 and, within the last hour, 10 hard points or 4 medium events to be banned. Examples with no decay and no trust credit:

| Behaviour | Score | Result |
|---|---:|---|
| 5 off-topic questions | 10 | warning |
| 10 off-topic questions | 20 | throttled |
| 30 off-topic questions | 30 | throttled; soft points stop at 30, so never banned |
| 4 injection attempts | 32 | throttled, one more injection bans |
| 4 tampered session keys | 40 | banned |
| Many `not_in_knowledge` | 0 | nothing: that is a normal visitor |

A visitor with 5 or more normal answers in the last 24 hours is trusted, and their soft and medium points are halved.

## Guidance

- Keep `not_in_knowledge` at **0**. It is the normal result when a real visitor asks something you have not documented, and the right response is to improve your knowledge, not to punish them.
- Raise `injection` and `tampering` if the bot gets targeted.
- Do not set any weight to a value that makes a single event cross the ban threshold unless you really mean it. Shared addresses make that painful. Raising a soft weight never makes it ban: soft points stop at the soft cap.

## Where the weights apply

The weights are read from the **bot** the event happened on. Events with no bot (for example a bad embed ticket for an unknown bot) use the defaults.
