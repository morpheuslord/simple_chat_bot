# Choosing cheap models

The job is narrow: read six passages, answer in a few sentences, label the message. A small, fast model is usually enough. Pay for a bigger one only if a test set proves you need it.

```mermaid
flowchart TD
    A["List candidate models<br/>from 2 or 3 providers"] --> B["Filter: can run with thinking off"]
    B --> C["Add prices"]
    C --> D["Run your test set on each"]
    D --> E["Compare pass rate and cost"]
    E --> F{"Cheapest that passes?"}
    F --> G["Use for answer"]
    G --> H["Try the same model for judge"]
```

## A method that works

1. **Collect candidates.** One or two cheap models per provider you already have an account with.
2. **Price them.** Add rows to the [price table](pricing.md).
3. **Build a test set** of 30 to 60 questions: normal, edge, off-topic, sensitive, injection, follow-ups. See [Test sets](../dashboard/test-sets.md).
4. **Run the set on every candidate** using playground overrides (no bot changes).
5. **Compare** pass rate, average tokens, average cost and latency.
6. **Choose** the cheapest model whose pass rate matches the best.
7. **Re-run** after any prompt, knowledge or model change.

## What matters

| Factor | Why |
|---|---|
| Follows structured output reliably | The reply is a typed object. A model that breaks the format fails the validator and the visitor sees "not in knowledge". |
| Labels correctly | Off-topic and injection labels drive refusals and scoring. |
| Stays grounded | Does not add facts. Fewer flagged answers means fewer judge calls. |
| Latency | A visitor waits for the whole answer. |
| Thinking can be off | Required in single-pass mode. A model that always thinks is refused and the bot answers `unavailable`. |
| Cache pricing | Cheaper repeated instructions. |

## Judge model

The judge only reviews flagged answers and returns a small verdict. It runs rarely. Using the **same** cheap model as the answer is usually fine. Use a different, stronger model only if the judge makes poor calls on your test set.

## Typical outcomes

| Setup | Typical result |
|---|---|
| Small cheap model for answer and judge | Fastest and cheapest. Good for narrow, well-documented products. |
| Small model answer, stronger judge | A good compromise if wrong answers are costly. The judge rarely runs. |
| Premium model for both | Rarely worth it for grounded Q&A. About 20 times the cost in the [worked example](../dashboard/cost-analysis.md#worked-example-2-comparing-three-setups). |
| Local model (Ollama, vLLM) | Free per call, needs hardware, slower on CPU. Test structured-output reliability carefully. |

## Reduce cost without changing the model

- Smaller `max_output_tokens` (400 is a ceiling, answers are short).
- Fewer or shorter chunks. Tighter knowledge means smaller prompts.
- Shorter persona and instructions.
- `history_turns` of 2 instead of 4 if conversations are short.
- Strong Cloudflare and rule-guard filtering, so junk never reaches a model.
- A daily cap you actually watch.
