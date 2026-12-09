# Providers and models

All model work goes through **Pydantic AI**, using each provider's **native** API wherever Pydantic AI has one, not the generic Chat Completions shape.

```mermaid
flowchart LR
    BOT["Bot config<br/>answer, judge, fallback"] --> MF["ModelFactory"]
    MF --> OA["OpenAIResponsesModel"]
    MF --> AN["AnthropicModel"]
    MF --> GO["GoogleModel"]
    MF --> GR["GroqModel"]
    MF --> MI["MistralModel"]
    MF --> OR["OpenRouterModel"]
    MF --> BE["BedrockConverseModel"]
    MF --> OL["OllamaModel"]
    MF --> OC["OpenAIChatModel<br/>custom OpenAI-compatible endpoints"]
    OA --> P1["OpenAI Responses API"]
    AN --> P2["Anthropic Messages API"]
    GO --> P3["Gemini API"]
    OC --> P4["Chat Completions style endpoint<br/>vLLM, LM Studio, LiteLLM"]
```

| Page | Contents |
|---|---|
| [Provider reference](reference.md) | Each supported provider, what you enter, notes |
| [Thinking off](thinking-off.md) | The settings that turn reasoning off, and the models that are refused |
| [Pricing table](pricing.md) | How prices are stored and used |
| [Choosing cheap models](choosing-models.md) | How to pick models, with a method |

## Design rules

- **Native APIs first.** Each provider kind maps to its own Pydantic AI model class. The generic OpenAI-compatible class is used only for the `openai_compatible` kind (vLLM, LM Studio, LiteLLM and other custom endpoints).
- **Only function tools and `ToolOutput`.** Provider-only built-in tools are avoided, so behaviour is the same on every provider.
- **Optional fallback model** per bot, using Pydantic AI's `FallbackModel`. SDK-level retries are set to 0 when a fallback is configured.
- **Provider failure shows the `unavailable` message** and adds no score. It is not the visitor's fault.
- **Credentials are sealed** with AES-256-GCM in Postgres and never leave the server.
- **Pydantic AI is pinned** to the exact version `2.80.0`. Upgrades go through CI.

## Embeddings are local

Embeddings (knowledge and query) use a local `sentence-transformers` model, `BAAI/bge-small-en-v1.5`. There is no provider cost for embeddings and no data leaves your server for them. The `embed_query` stage appears in usage with zero cost.

## Tracing

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send OpenTelemetry traces to any OTLP backend. Message content is excluded. Logfire is not required.
