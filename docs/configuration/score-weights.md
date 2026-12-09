# Score weights

Each scoring event adds points to the address's score. Defaults are below. They are editable **per bot** (`config.score_weights`), so a bot that sells to a technical audience can weigh `sensitive` differently from a consumer bot.

## Default weights

| Event (`ScoringEvent`) | Key | Points | When it is raised |
|---|---|---:|---|
| `OFF_TOPIC` | `off_topic` | 2 | Model labels the message `off_topic` |
| `SENSITIVE` | `sensitive` | 3 | Message probes restricted topics (label `sensitive`) |
| `NOT_IN_KNOWLEDGE` | `not_in_knowledge` | 0 | On topic, but nothing in the knowledge base. Normal. |
| `RATE_LIMITED` | `rate_limited` | 3 | A rate limit was hit |
| `FAILED_VERIFICATION` | `failed_verification` | 4 | Failed or reused challenge, bad Turnstile result, bad embed ticket |
| `HEADER_MISMATCH` | `header_mismatch` | 5 | `Sec-Fetch-*`, `Origin` or `Referer` wrong |
| `PROTOCOL_VIOLATION` | `protocol_violation` | 5 | Bad schema, size or content type |
| `ABUSIVE` | `abusive` | 6 | Abusive language |
| `INJECTION` | `injection` | 8 | Prompt-injection attempt (rules or model label) |
| `TAMPERING` | `tampering` | 10 | Replay, bad sequence, tampered session key or media signature |

!!! note "Key names"
    The dashboard shows human labels. The keys in `score_weights` are the lower-case event names above. Each weight is a whole number from 0 to 1000. Unknown keys and non-integer values are ignored when points are added, and a missing key falls back to the default in the table.

## Reading the weights

```mermaid
flowchart LR
    subgraph Low["Low: curiosity"]
        A["not_in_knowledge 0"]
        B["off_topic 2"]
        C["sensitive 3"]
        D["rate_limited 3"]
    end
    subgraph Mid["Medium: probing"]
        E["failed_verification 4"]
        F["header_mismatch 5"]
        G["protocol_violation 5"]
        H["abusive 6"]
    end
    subgraph High["High: attacking"]
        I["injection 8"]
        J["tampering 10"]
    end
```

At the default thresholds an address needs to reach 35 to be banned. Examples with no decay:

| Behaviour | Points | Result |
|---|---:|---|
| 5 off-topic questions | 10 | warning |
| 10 off-topic questions | 20 | throttled |
| 4 injection attempts | 32 | throttled, one more event bans |
| 4 tampered session keys | 40 | banned |
| Many `not_in_knowledge` | 0 | nothing: that is a normal visitor |

## Guidance

- Keep `not_in_knowledge` at **0**. It is the normal result when a real visitor asks something you have not documented, and the right response is to improve your knowledge, not to punish them.
- Raise `injection` and `tampering` if the bot gets targeted.
- Do not set any weight to a value that makes a single event cross the ban threshold unless you really mean it. Shared addresses make that painful.

## Where the weights apply

The weights are read from the **bot** the event happened on. Events with no bot (for example a bad embed ticket for an unknown bot) use the defaults.
