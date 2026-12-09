# Providers and prices

A bot needs a model provider before it can answer. Providers are managed on the **Providers & pricing** page.

## Add a provider

1. **Providers**, **Add provider**.
2. Choose the **kind**: OpenAI, Anthropic, Google, Groq, Mistral, OpenRouter, Bedrock, Ollama or OpenAI-compatible.
3. Enter the credentials. They are **write-only**: sealed with AES-256-GCM before they reach Postgres, and never shown again.
4. For Ollama, vLLM or any OpenAI-compatible endpoint, also enter the **base URL**.
5. Click **Test**. The dashboard makes one tiny live call and reports success, latency and a short reason on failure.

```mermaid
sequenceDiagram
    actor A as Admin
    participant D as Dashboard
    participant API as api-admin
    participant DB as Postgres
    participant P as Provider
    A->>D: Kind, name, credentials
    D->>API: POST /providers
    API->>API: Seal credentials (AES-256-GCM)
    API->>DB: Store sealed bytes
    API-->>D: Provider (credentials_set true, never the values)
    A->>D: Test
    D->>API: POST /providers/id/test
    API->>P: One tiny call
    P-->>API: ok or error
    API-->>D: ok, latency, short detail
```

## Credentials per kind

| Kind | Fields |
|---|---|
| `openai`, `anthropic`, `google`, `groq`, `mistral`, `openrouter` | `api_key` |
| `openai_compatible`, `ollama` | `api_key` (optional), plus `base_url` |
| `bedrock` | `access_key_id`, `secret_access_key`, `region`, `session_token` (optional) |

## Prices

Spend tracking and caps need prices. Open **Prices** and either:

- click **Import defaults** to load the built-in price data (the same data Pydantic AI uses for its cost figures), which never overwrites your manual rows, or
- add or edit rows by hand: input, output, cache-read and cache-write price per million tokens.

A model with no price costs `0` in reports and is listed as *unpriced*, so a cap cannot protect you from it. **Always price the models you use.** See [Pricing table](../providers/pricing.md).

## Pick the models

Choose a cheap model that can run with thinking off. See [Choosing cheap models](../providers/choosing-models.md). In single-pass mode the dashboard only lets you select models that can run that way.
