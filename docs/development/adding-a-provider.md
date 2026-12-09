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

1. **Kind.** Add `example` to the provider kind enum in `scb_core` and to the allowed values for `providers.kind` (a new Alembic migration if the column is constrained). Keep the dashboard's `ProviderKind` type in sync.
2. **Credentials.** Declare which credential keys the kind accepts (for example `api_key`) and which are optional. The admin API validates against this list, and unknown keys are refused.
3. **ModelFactory.** Extend the existing `ModelFactory` (do not write a second factory). Return the **native** Pydantic AI model class if one exists. Use the generic OpenAI-compatible class only when there is no native class.
4. **Thinking off.** Add the provider-specific setting that disables or minimises reasoning, and teach the capability check which models cannot be made non-reasoning, so the dashboard marks them not single-pass capable.
5. **Prices.** Make sure the default price import knows the provider's models, or document that rows are manual.
6. **Tests.** Cover: factory returns the right model class, credentials are opened from `SecretBox` and never logged, thinking-off is applied, a non-capable model is rejected in single-pass mode, a failing provider yields the `unavailable` reply, fallback works. Use `TestModel` and `FunctionModel`. Real model calls are blocked.
7. **Docs.** Add a row to [Provider reference](../providers/reference.md) and [Thinking off](../providers/thinking-off.md).

## Checklist

- [ ] No secrets in logs, errors or API responses
- [ ] Provider test button works with a tiny call
- [ ] Credentials remain write-only in the admin API
- [ ] `egress` network is enough for the provider's host
- [ ] Docs updated
