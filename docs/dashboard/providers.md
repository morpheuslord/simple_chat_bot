# Providers and pricing

## Providers

| Action | Notes |
|---|---|
| Add | Name, kind, credentials, base URL (for Ollama and OpenAI-compatible), enabled |
| Edit | Rename, change base URL, enable or disable. Sending credentials **replaces the whole stored set**. |
| Test | One tiny live call. Returns `ok`, latency and a short, secret-free reason. |
| Delete | Refused with `409` while any bot uses the provider |

Credentials are **write-only**. They are sealed with AES-256-GCM before they reach Postgres and are never returned, logged or echoed in errors. The list shows `credentials_set` and which fields are set, never the values.

See [Provider reference](../providers/reference.md) for each kind.

## Prices

The price table feeds spend tracking, spend caps and the calculator.

| Column | Meaning |
|---|---|
| Provider kind | For example `openai` |
| Model name | The exact model identifier you configure on bots |
| Input per million | USD per million input tokens |
| Output per million | USD per million output tokens |
| Cache read per million | USD per million cached input tokens read |
| Cache write per million | USD per million cached input tokens written |
| Source | `default` (imported) or `manual` (you edited it) |

Actions:

- **Add or edit a row** (an upsert by provider kind and model name, result becomes `manual`).
- **Import defaults**: copies built-in prices without overwriting manual rows and reports how many rows were added, updated and kept. In this build the built-in price source is not wired, so it answers `503 unavailable`. Add rows by hand. Models in the `genai-prices` catalog are still priced at run time without a row.
- **Delete** a row.

```mermaid
flowchart LR
    I["Import defaults"] --> T[("model_prices")]
    E["Manual edit"] --> T
    T --> S["Spend tracking<br/>caps and reports"]
    T --> C["Calculator"]
```

!!! tip "Verify against the provider"
    Prices change. Imported defaults are a starting point. Check the provider's price page for the models you actually use, and edit them. Manual rows are never overwritten by an import.
