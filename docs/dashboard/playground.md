# Model playground

Run questions through the **real** answer pipeline without being a visitor. Same stages, same checks, full detail in the result.

```mermaid
sequenceDiagram
    actor A as Admin
    participant D as Dashboard
    participant API as api-admin
    participant P as AnswerPipeline
    A->>D: Pick bot, type question, optional overrides
    D->>API: POST /playground/run
    API->>API: Skip gateway checks (admin signed in), check the test spend cap
    API->>P: ChatTurn with test_overrides
    P-->>API: ChatReply with full trace
    API->>API: Store usage as test spend (is_test)
    API-->>D: RunResult
```

## Run

1. Choose a **bot**.
2. Type a question, or build a short multi-turn conversation (up to 12 messages, the last from the user).
3. Optionally override the **answer** model and the **judge** model for this run only. The bot's saved config is never changed. Overriding the answer model also drops the bot's fallback model for that run, so it uses exactly the model you picked.
4. Run.

## Result view

| Section | Shows |
|---|---|
| Reply | Final text, label, language, images (the approved images the bot would show) |
| Searches | Every query, the passages returned, scores |
| Citations | Which passages the model cited |
| Checks | Grounding result (`passed`, `failed`, `skipped`), judge verdict if the judge ran |
| Stages | Per stage: model, input, output and cache tokens, model requests, tool calls, latency, cost. Stages that used no model show provider kind `none` (guard paths, pleasantries), and the query embedding shows `local` at zero cost |
| Totals | Summed tokens, requests, latency and cost |

## Compare

Run the **same** question on up to **4 model setups** side by side. Each setup is a label plus overrides. They run concurrently, and one failing does not fail the others. The table compares answer text, tokens, latency and cost.

```mermaid
flowchart LR
    Q["One question"] --> S1["Setup A: current"]
    Q --> S2["Setup B: cheaper model"]
    Q --> S3["Setup C: bigger model"]
    Q --> S4["Setup D: different judge"]
    S1 & S2 & S3 & S4 --> T["Side-by-side table<br/>answer, tokens, latency, cost"]
```

## Test spend

Playground spend is tracked as **test spend** (`is_test = true`), with its own daily cap (`test_spend_cap_usd`, 1.00 USD until you change it) that is shared by all bots and all runs. It never counts toward a bot's visitor cap. The cap is checked before each run. When it is reached the API answers `429 test_cap_reached`.

## When to use it

- Before going live, to check answers and labels.
- After a knowledge change, to see what retrieval does.
- When choosing a cheaper model, to compare answers and cost on real questions.
- When investigating a bad answer from the [Requests](requests.md) page: paste the question and look at the trace.

Turn good questions into a [test set](test-sets.md).
