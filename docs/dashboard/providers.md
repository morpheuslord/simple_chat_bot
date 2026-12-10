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

The price table feeds spend tracking, spend caps and the calculator. Models without a row are priced automatically from the genai-prices catalog, which the worker refreshes daily (see [Pricing](../providers/pricing.md#automatic-updates)).

**Automatic prices** shows where the catalog came from (downloaded at a given time, or the data built into genai-prices), the last successful check, and the reason if the last refresh failed (the previous prices stay in use). **Refresh now** downloads the latest list immediately. The **Update prices automatically every day** switch needs `settings: edit`; turn it off on installs without internet.

**Models in use** lists every model a bot is set to use or that ran in the last 30 days, with its price source:

- **Auto**: the catalog price, with when the catalog was updated.
- **Manual override**: a price someone typed in. **Revert to auto** goes back to the catalog price.
- **Missing price**: the catalog does not know the model (local, custom or very new models). **Set price** fills the form below; until then its cost counts as zero.

The model field of the price form suggests names from the catalog as you type.

| Column | Meaning |
|---|---|
| Provider kind | For example `openai` |
| Model name | The exact model identifier you configure on bots |
| Input per million | USD per million input tokens |
| Output per million | USD per million output tokens |
| Cache read per million | USD per million cached input tokens read |
| Cache write per million | USD per million cached input tokens written |
| Source | **Auto** (`default`, from the catalog) or **Manual override** (`manual`, you edited it) |

Actions:

- **Add or edit a row** (an upsert by provider kind and model name, result becomes `manual`).
- **Revert to auto** on a manual row: back to the catalog price.
- **Import all catalog prices**: copies every catalog price into the table without overwriting manual rows and reports how many rows were added, updated and kept. Models in the catalog are priced at run time even without a row, so this is optional.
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
