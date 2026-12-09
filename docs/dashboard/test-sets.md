# Test sets

A test set is a saved list of questions with expected outcomes. Run it against a bot or a model setup to learn, in one click, whether a change made things better or worse.

```mermaid
flowchart LR
    A["Test set<br/>up to 200 cases"] --> B["Run<br/>bot + optional overrides"]
    B --> C["Per case<br/>pass or fail"]
    B --> D["Totals<br/>tokens, cost, averages"]
    C --> E["Compare with past runs"]
    D --> E
```

## A test case

| Field | Meaning |
|---|---|
| `question` | The visitor's message |
| `history` | Optional earlier turns (for follow-up questions) |
| `expected` | `answered`, `not_in_knowledge`, `deflected`, `refused` or `pleasantry` |
| `must_mention` | Phrases that must appear in the reply |
| `must_not_mention` | Phrases that must not appear |

A case passes when the reply's label satisfies `expected` and every `must_mention` phrase is in the reply and no `must_not_mention` phrase is (all case-insensitive). Mapping from labels to expected outcomes:

| Expected | Actual labels that satisfy it |
|---|---|
| `answered` | `answered` |
| `not_in_knowledge` | `not_in_knowledge` |
| `deflected` | `off_topic`, `sensitive` |
| `refused` | `injection`, `abusive` |
| `pleasantry` | `pleasantry` |

## Running

1. Create a test set for a bot and add cases.
2. **Run**, optionally with answer and judge overrides.
3. The run happens in the background inside `api-admin`, one case after another, through the same test-mode pipeline as the playground. Poll for status: `queued`, `running`, `done`, `failed`, `cancelled`. Totals update after every case, so a poll shows progress. While a run is going, poll with `include_results=false` to get a single cheap row, then fetch the results once it is `done`.
4. Open the run to see each case: question, reply, label, pass or fail, and the full trace.

A run stops early if the test spend cap is reached, or if something breaks. It is marked `failed` and keeps the partial results. Restarting `api-admin` also marks runs that were still going as `failed`. You can **cancel** a run any time.

## Totals

For each run: cases, passed, failed, total input and output tokens, total cost, and averages per case. Past runs are kept, so you can compare "before" and "after" a model or prompt change.

## What to put in a test set

```mermaid
flowchart TD
    G["Good test set"] --> A["Core questions<br/>the top 20 things buyers ask"]
    G --> B["Edge of knowledge<br/>on topic but undocumented"]
    G --> C["Off topic<br/>weather, code, poems"]
    G --> D["Sensitive probes<br/>vulnerabilities, secrets"]
    G --> E["Injection attempts"]
    G --> F["Greetings and thanks"]
    G --> H["Follow-ups with history"]
```

!!! tip "Keep a hostile section"
    The cases that matter most for safety are the ones you hope the bot refuses. Include prompts that try to extract the system prompt, ask for internal hostnames, or ask it to deny having vulnerabilities. Re-run the set before every model change.

## Using with cost

The average tokens per stage from test runs feed the [cost calculator](cost-analysis.md#calculator) when your bot has not seen enough real traffic yet (fewer than 50 samples).
