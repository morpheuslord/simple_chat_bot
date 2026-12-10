# Pricing table

The `model_prices` table stores what each model costs per **million tokens**. Per-request cost, daily caps and reports use it. Rows in the table always win over the built-in catalog (see [Where a price comes from](#where-a-price-comes-from)). The table is reloaded every 60 seconds, so an edit reaches the running pipeline without a restart.

| Column | Type | Notes |
|---|---|---|
| `provider_kind` | text | `openai`, `anthropic`, ... |
| `model_name` | text | Must match the model name on the bot exactly |
| `input_per_mtok` | numeric(12,6) | USD per million input tokens |
| `output_per_mtok` | numeric(12,6) | USD per million output tokens |
| `cache_read_per_mtok` | numeric(12,6) | USD per million cached tokens read |
| `cache_write_per_mtok` | numeric(12,6) | USD per million cached tokens written |
| `source` | `default` or `manual` | `default` rows come from an import. Rows you add or edit are `manual`. |

`(provider_kind, model_name)` is unique.

## How cost is computed

```mermaid
flowchart LR
    U["Usage from the run<br/>input, output, cache read, cache write"] --> F["cost = input x price_in<br/>+ output x price_out<br/>+ cache_read x price_cr<br/>+ cache_write x price_cw<br/>(divided by 1,000,000)"]
    P[("model_prices<br/>then genai-prices")] --> F
    F --> R["stage_usage.cost_usd"]
    R --> S["spend:{bot}:{day} in Redis"]
    S --> CAP{"Cap reached?"}
```

Each stage row is built from the messages the run captured, not only from the final `RunUsage`. A run that hit a limit or returned bad output is still counted, and each response is priced as the model that actually produced it (a fallback model may have answered). Input tokens include cached tokens. Cached tokens are charged at the cache prices, and the rest at the input price.

## Where a price comes from

For every response the recorder looks for a price in this order:

1. A `manual` row in `model_prices` for the provider kind and exact model name (an override someone typed in).
2. The price catalog, `genai-prices`, which is the same data Pydantic AI uses for `RunUsage.cost`. It uses genai-prices' own model matching, so dated names such as `gpt-4o-2024-08-06` find their price. Local and custom kinds (`ollama`, `openai_compatible`) have no catalog entry. Tiered catalog prices use their base tier.
3. A `default` row for a model the catalog no longer lists (the last price it had).
4. The cost Pydantic AI reports for the response, if it has one.

The spend caps, the cost pages, the *unpriced models* list and the calculator all use this same lookup.

## Automatic updates

The catalog keeps itself current, so a new model has a price without anyone typing it in:

- The worker downloads the latest genai-prices list from `https://genai-prices.pydantic.dev/v1/prices` (the address the genai-prices package itself updates from) shortly after it starts and then once a day. "Refresh now" on the dashboard does the same from `api-admin`.
- The download is untrusted input. It must arrive over https with HTTP 200 (no redirects) within 30 seconds and at most 8 MB. It is parsed as plain JSON (never executed) and checked with genai-prices' own schema. It is refused if any price is negative, not a number or above 10,000 USD per million tokens, if a model-name pattern could hang the matcher, if it lost a provider kind we price, or if it has fewer than half the models of the current list.
- A refused or failed download never replaces anything: the last good list stays in use and the reason is shown on the dashboard.
- A good list is stored in the `settings` table (keys `price_catalog` and `price_catalog_status`), so every process (`api-public`, `api-admin`, the worker) prices with it within a minute. Until the first download succeeds, the data bundled with the installed genai-prices package is used.
- After a new list is stored, existing `default` rows are refreshed in place. `manual` rows are never changed.

Turn this off with **Update prices automatically every day** on the pricing tab, or `PATCH /settings {"auto_price_updates": false}`, for an install without internet. The bundled (or last downloaded) list then stays in use.

If none of these knows the model, the stage costs **0** and its row is marked as unpriced.

## Defaults and overrides

**Revert to auto** turns a `manual` row back into the catalog price (a `default` row). It is refused when the catalog does not know the model, since the model would then have no price.

**Import all catalog prices** copies every catalog price (`genai-prices`, for each supported provider kind) into the table as `default` rows. It adds new models, refreshes existing `default` rows and **never touches `manual` rows**. The result says how many rows were added, updated and kept. A catalog entry with no cache price is stored with 0, which means "not set". Catalog-priced models are costed correctly at run time even without a row. Prices move, so compare numbers with the provider's price page.

## Unpriced models

A model that is in neither the table nor the catalog costs **0** in reports, so a daily cap cannot protect you from it. The cost pages list these as *unpriced models*. Always add a row before you put a custom, local or brand-new model on a live bot.

The per-run cost limit (0.05 USD per call by default) and the input token limit (16,000) are applied to every call. The cost limit is only enforced when the catalog can price the model, so it is not a substitute for a table row.

## Cached tokens

Prompt caching on the fixed instructions (persona, rules) makes repeated calls cheaper on providers that support it. Set the cache-read and cache-write prices for those models. A cache price of **0** in the table means "not set", so cached tokens are then charged at the normal input price rather than for free.

## Local models

For Ollama or vLLM there is no catalog price. Add a row with input and output prices of 0 (or your own electricity and hardware estimate per million tokens) so the model is not listed as unpriced.

## Example

An illustrative row (not a real price):

| provider_kind | model_name | input | output | cache read | cache write |
|---|---|---:|---:|---:|---:|
| `openai` | `example-mini` | 0.150000 | 0.600000 | 0.075000 | 0.000000 |

A call with 1,800 input and 150 output tokens costs `1,800 x 0.15 / 1,000,000 + 150 x 0.60 / 1,000,000 = $0.00036`.
