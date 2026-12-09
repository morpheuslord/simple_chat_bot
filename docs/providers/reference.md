# Provider reference

| Kind | Pydantic AI model class | You enter | Notes |
|---|---|---|---|
| `openai` | `OpenAIResponsesModel` (Responses API) | `api_key` | Use non-reasoning models. `gpt-5`, `gpt-5-mini` and o-series models are refused in single-pass mode. |
| `anthropic` | `AnthropicModel` (Messages API) | `api_key` | Extended thinking is disabled explicitly. Prompt caching helps with the fixed instructions. |
| `google` | `GoogleModel` (Gemini API) | `api_key` | Gemini 2.5 Pro and Flash, and Gemini 3 models, are refused in single-pass mode. |
| `groq` | `GroqModel` | `api_key` | Very fast inference on open models. `gpt-oss` models are refused. |
| `mistral` | `MistralModel` | `api_key` | Prefer non-reasoning models. |
| `openrouter` | `OpenRouterModel` | `api_key` | One key, many models. The same refusal rules apply to the underlying model. |
| `bedrock` | `BedrockConverseModel` (Converse API) | `access_key_id`, `secret_access_key`, `region`, optional `session_token` | Region must match where the model is enabled. |
| `ollama` | `OllamaModel` | `base_url` (required), optional `api_key` | Local models. Reachable from the `egress` network. |
| `openai_compatible` | `OpenAIChatModel` with a custom endpoint | `base_url` (required), optional `api_key` | vLLM, LM Studio, LiteLLM, any compatible endpoint. |

Any kind accepts an optional `base_url` override. Only `ollama` and `openai_compatible` require one.

## The model call

```mermaid
sequenceDiagram
    participant A as Answer agent
    participant F as ModelFactory
    participant S as SecretBox
    participant DB as Postgres
    participant P as Provider
    A->>F: build(provider_id, model_name, thinking off)
    F->>DB: Load provider row
    F->>S: open(sealed credentials)
    S-->>F: credentials in memory only
    F-->>A: Pydantic AI model object
    A->>P: One request, native API
    P-->>A: Structured output
```

Credentials exist in memory only for the life of the request. They are never logged.

## Adding a provider in the dashboard

See [Providers and pricing](../dashboard/providers.md) and [first provider](../getting-started/first-provider.md).

## Network access

Provider calls leave the stack through the `egress` network from `api-public` and `api-admin` (playground, test runs and the provider test). The worker makes no model calls. Allow outbound HTTPS to the provider's host. For a local Ollama on the same machine, use its LAN or host address as `base_url`, since containers cannot use `localhost` for the host.

## Fallback

If a bot has a fallback model, a failure of the primary (timeout, 5xx, rate limit) tries the fallback. Both are recorded as usage. With a fallback set, the SDK's own retry count is 0 so that failures surface quickly instead of retrying slowly.

## Choosing where data goes

The visitor's message, the recent turns and the retrieved passages are sent to the provider so it can answer. Choose a provider whose data-handling terms suit your content. Self-hosted Ollama or vLLM keeps everything local, at the cost of hardware.
