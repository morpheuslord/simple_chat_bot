# Thinking off

The platform's rule: answers must be **quick and correct**. Reasoning (or "thinking") makes models slower and more expensive, and a grounded answer from retrieved passages does not need it. So every model runs with reasoning **off** in single-pass mode.

```mermaid
flowchart TD
    M["Selected model"] --> S["ModelFactory builds it with<br/>thinking=False and tight limits"]
    S --> C{"Can this model run<br/>with no thinking at all?"}
    C -->|yes| OK["Model is built and used"]
    C -->|no| NO["ModelNotSinglePassCapable<br/>refused in single-pass mode"]
    NO --> UN["Visitor gets the unavailable message<br/>no score, no model call"]
```

## What the factory sends

Every model the factory builds gets Pydantic AI's unified `thinking=False` setting. Pydantic AI turns it into the right wire value for each provider. On top of that, Anthropic and Gemini get their own explicit "off" switch.

| Provider | Setting applied |
|---|---|
| OpenAI | `thinking=False`, which Pydantic AI sends as `reasoning.effort = 'none'` on the Responses API |
| Anthropic | `thinking=False` plus `anthropic_thinking = {'type': 'disabled'}` |
| Google | `thinking=False` plus `google_thinking_config = {'thinking_budget': 0}`, but only for models that really turn thinking off with a zero budget |
| Groq, Mistral, OpenRouter, Bedrock | `thinking=False`, mapped by Pydantic AI to that provider's equivalent |
| Ollama and OpenAI-compatible | `thinking=False`, mapped by Pydantic AI. Whether the server honours it depends on the server and model. |

The same call settings also cap output tokens (the bot's `max_output_tokens`) and set the request timeout (the bot's `answer_timeout_s`). When a bot has a fallback model, SDK retries are 0 so the fallback takes over at once.

## Models that are refused

A model that cannot disable thinking is refused in single-pass mode. The factory raises `ModelNotSinglePassCapable` when it builds the model, using the model profile that Pydantic AI reports.

| Family | Why it is refused |
|---|---|
| OpenAI `gpt-5` and `gpt-5-mini` | Reasoning is always on. Only the effort can be lowered. |
| OpenAI o-series (`o1`, `o3`, `o4-mini` and similar) | Always reasoning |
| `gpt-oss` models (on any host) | Always reasoning |
| Gemini 2.5 Pro and 2.5 Flash | Thinking cannot be switched off |
| Gemini 3 models | "Off" is only the lowest thinking level, so the model still thinks |

Pick a non-reasoning model instead (for example a small "mini", "haiku", "flash-lite" or "instruct" class model). The list above follows the profiles in the pinned Pydantic AI version (2.80.0), so it can change when that version is bumped.

!!! note "Where the refusal shows up"
    The check runs in two places. When you save a bot, the admin API asks `ModelFactory.describe` about the answer, judge and fallback models and answers `422 validation_error` with a field error `config.models.<stage>: not single-pass capable`, so the bot is not saved. The same check runs again whenever the answer or judge model is built, so a model that became refused later (for example after a Pydantic AI upgrade) gives the visitor the `unavailable` message instead. In the [Model playground](../dashboard/playground.md) such a run's notes say `answer model unavailable`.

    A provider that is disabled or cannot be built is allowed at save time. The bot answers `unavailable` until it is fixed. The provider **Test** button reports the model it used and adds "(can't turn thinking off)" when that model is refused.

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
