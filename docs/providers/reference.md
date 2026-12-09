# Provider reference

| Kind | Native API used | You enter | Notes |
|---|---|---|---|
| `openai` | OpenAI **Responses** API | `api_key` | Use non-reasoning models, or reasoning models at the lowest effort. |
| `anthropic` | Anthropic **Messages** API | `api_key` | Extended thinking stays off. Prompt caching helps with the fixed instructions. |
| `google` | Google **Gemini** API | `api_key` | Thinking budget set to zero where the model allows it. |
| `groq` | Groq API | `api_key` | Very fast inference on open models. |
| `mistral` | Mistral API | `api_key` | Prefer non-reasoning models. |
| `openrouter` | OpenAI-compatible | `api_key` | One key, many models. Check each model supports turning reasoning off. |
| `bedrock` | AWS Bedrock Converse | `access_key_id`, `secret_access_key`, `region`, optional `session_token` | Region must match where the model is enabled. |
| `ollama` | OpenAI-compatible | `base_url`, optional `api_key` | Local models. Reachable from the `egress` network. |
| `openai_compatible` | OpenAI-compatible | `base_url`, optional `api_key` | vLLM, LM Studio, LiteLLM, any compatible endpoint. |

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

Provider calls leave the stack through the `egress` network from `api-public`, `api-admin` (playground and provider test) and `worker` (optional screening pass). Allow outbound HTTPS to the provider's host. For a local Ollama on the same machine, use its LAN or host address as `base_url`, since containers cannot use `localhost` for the host.

## Fallback

If a bot has a fallback model, a failure of the primary (timeout, 5xx, rate limit) tries the fallback. Both are recorded as usage. With a fallback set, the SDK's own retry count is 0 so that failures surface quickly instead of retrying slowly.

## Choosing where data goes

The visitor's message, the recent turns and the retrieved passages are sent to the provider so it can answer. Choose a provider whose data-handling terms suit your content. Self-hosted Ollama or vLLM keeps everything local, at the cost of hardware.
