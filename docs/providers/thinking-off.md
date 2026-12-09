# Thinking off

The platform's rule: answers must be **quick and correct**. Reasoning (or "thinking") makes models slower and more expensive, and a grounded answer from retrieved passages does not need it. So every model runs with reasoning **off** in single-pass mode.

```mermaid
flowchart TD
    M["Selected model"] --> C{"Can reasoning be disabled<br/>or set to the lowest level?"}
    C -->|yes| OK["single-pass capable<br/>selectable"]
    C -->|no| NO["marked not single-pass capable<br/>not selectable"]
    OK --> F["ModelFactory applies the<br/>provider-specific setting"]
```

## Per provider

The `ModelFactory` applies the right setting for each provider. The table shows the intent. The exact parameter names follow the Pydantic AI version pinned in the repository.

| Provider | How thinking is kept off |
|---|---|
| Anthropic | No extended thinking requested (thinking disabled). |
| OpenAI | Non-reasoning models need nothing. Reasoning models are run at the lowest or "none" reasoning effort. |
| Google | Thinking budget set to zero. Models that cannot disable thinking are marked not capable. |
| Groq | Reasoning effort set to none, or reasoning output hidden, for models that support it. |
| Mistral | Non-reasoning models only. |
| OpenRouter | Reasoning disabled in the request for models that allow it. |
| Bedrock | No thinking configuration added to the request. |
| Ollama and OpenAI-compatible | Thinking disabled where the server supports it (for example the `think` option). |

!!! note "Capability flags"
    The dashboard marks each model **single-pass capable** or not. A model that always reasons (some newer "thinking-only" models) is not selectable in single-pass mode. If a model you want is missing from the list, it cannot be made to answer without reasoning.

## Why not just let it think

| With thinking | Without thinking |
|---|---|
| Seconds to tens of seconds | Usually under two seconds |
| Many hidden output tokens billed | Only the visible answer is billed |
| Unpredictable cost per message | Predictable cost |
| Helps hard puzzles | Not needed: the passages contain the answer |

The grounding check, not model reasoning, is what protects correctness.

## Verifying it

In the [Model playground](../dashboard/playground.md), run a question and read the stage row. Output tokens should be about the length of the visible answer (JSON wrapper included). If a stage shows hundreds or thousands of output tokens for a short answer, the model is reasoning. Pick another model.
