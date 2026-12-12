# Adding a provider

Say you want to support a new provider called `example`.

```mermaid
flowchart TD
    A["1. Add kind to ProviderKind enum<br/>and the providers.kind check"] --> B["2. Credential field rules"]
    B --> C["3. ModelFactory branch"]
    C --> D["4. Thinking-off setting"]
    D --> E["5. Default prices"]
    E --> F["6. Tests"]
    F --> G["7. Docs"]
```

## Steps

1. **Kind.** Add `example` to `ProviderKind` in `scb_core/db/enums.py`. The `providers.kind` and `model_prices.provider_kind` columns are text with a CHECK constraint, so a new Alembic migration must widen both. Keep the dashboard's `ProviderKind` type and the admin API's `common.ProviderKind` in sync.
2. **Credentials.** Add the kind to `ALLOWED_CREDENTIAL_KEYS` and `REQUIRED_CREDENTIAL_KEYS` in the admin API's provider schemas, and to `ProviderCredentials` in `scb_core/llm/providers.py` if it needs a new field. Unknown or disallowed keys are refused.
3. **ModelFactory.** Extend the `match` in `ModelFactory.native_model` (do not write a second factory). Return the **native** Pydantic AI model class if one exists. Use `OpenAIChatModel` with a custom endpoint only when there is no native class.
4. **Thinking off.** `ModelFactory.call_settings` already sends `thinking=False` for every kind. Add a provider-specific "off" switch there only if the unified setting is not enough (as Anthropic and Gemini do), and teach `can_disable_thinking` which models cannot be made non-reasoning, so they are refused in single-pass mode.
5. **Prices.** Add the kind to `PriceBook._CATALOG_IDS` with its `genai-prices` provider id, or `None` if there is no public price list, in which case rows are manual.
6. **Tests.** Cover: factory returns the right model class, credentials are opened from `SecretBox` and never logged, thinking-off is applied, a non-capable model is refused in single-pass mode (also when a bot is saved), a failing provider yields the `unavailable` reply, fallback works. Use `TestModel` and `FunctionModel`. Real model calls are blocked.
7. **Docs.** Add a row to [Provider reference](../providers/reference.md) and [Thinking off](../providers/thinking-off.md).

## Checklist

- [ ] No secrets in logs, errors or API responses
- [ ] Provider test button works with a tiny call
- [ ] Credentials remain write-only in the admin API
- [ ] Outbound HTTPS to the provider's host is all it needs (no extra ports or services in `compose.yaml`)
- [ ] A refused (always-thinking) model is rejected when a bot is saved, and gives the `unavailable` reply if it ever reaches the pipeline
- [ ] Docs updated
