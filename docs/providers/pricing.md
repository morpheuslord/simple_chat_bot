# Pricing table

The `model_prices` table stores what each model costs per **million tokens**. Everything cost-related reads it: per-request cost, daily caps, reports and the calculator.

| Column | Type | Notes |
|---|---|---|
| `provider_kind` | text | `openai`, `anthropic`, ... |
| `model_name` | text | Must match the model name on the bot exactly |
| `input_per_mtok` | numeric(12,6) | USD per million input tokens |
| `output_per_mtok` | numeric(12,6) | USD per million output tokens |
| `cache_read_per_mtok` | numeric(12,6) | USD per million cached tokens read |
| `cache_write_per_mtok` | numeric(12,6) | USD per million cached tokens written |
| `source` | `default` or `manual` | Defaults come from import. Edits become manual. |

`(provider_kind, model_name)` is unique.

## How cost is computed

```mermaid
flowchart LR
    U["Usage from the run<br/>input, output, cache read, cache write"] --> F["cost = input x price_in<br/>+ output x price_out<br/>+ cache_read x price_cr<br/>+ cache_write x price_cw<br/>(divided by 1,000,000)"]
    P[("model_prices")] --> F
    F --> R["stage_usage.cost_usd"]
    R --> S["spend:{bot}:{day} in Redis"]
    S --> CAP{"Cap reached?"}
```

Spend is recorded from the run's usage, cross-checked with Pydantic AI's `RunUsage`.

## Defaults and overrides

**Import defaults** loads the price data Pydantic AI uses for its own cost figures. It adds or updates `default` rows and **never touches `manual` rows**. Prices move. Treat imported numbers as a starting point and compare them with the provider's price page.

## Unpriced models

A model with no row costs **0** in reports, so a cap cannot protect you from it. The cost pages list these as *unpriced models*. Always add a row before you put a model on a live bot.

## Cached tokens

Prompt caching on the fixed instructions (persona, rules) makes repeated calls cheaper on providers that support it. Set the cache-read and cache-write prices for those models, otherwise cached tokens are priced as 0 and the report understates or overstates spend.

## Local models

For Ollama or vLLM, set all four prices to 0 (or to your own electricity and hardware estimate per million tokens) so reports stay honest.

## Example

An illustrative row (not a real price):

| provider_kind | model_name | input | output | cache read | cache write |
|---|---|---:|---:|---:|---:|
| `openai` | `example-mini` | 0.150000 | 0.600000 | 0.075000 | 0.000000 |

A call with 1,800 input and 150 output tokens costs `1,800 x 0.15 / 1,000,000 + 150 x 0.60 / 1,000,000 = $0.00036`.
