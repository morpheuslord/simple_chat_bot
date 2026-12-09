# Single-pass answering

The owner's rule: answers must be **quick and correct**. No long multi-call agent loops. No model "thinking".

So the default answer mode is **single pass**.

```mermaid
flowchart TD
    M["Message"] --> G["Input guard<br/>rules only"]
    G --> R["Retrieve on the server<br/>no model involved"]
    R --> ONE["ONE model call<br/>answer + label together"]
    ONE --> RT["Route on label"]
    RT --> CHK["Grounding check<br/>no model call"]
    CHK -->|clean| OUT["Send"]
    CHK -->|flagged| J["Judge call<br/>only when flagged"]
    J --> OUT
```

## The rules of single pass

- **Exactly one model call per visitor message** on the normal path. The judge adds a second call only when the cheap check flags something.
- **Retrieval happens first, on the server.** The model is not given a search tool and does not decide what to look up.
- **Reasoning is off** on every model. See [Thinking off](../providers/thinking-off.md).
- **Low output cap** (default 400 tokens) and a **timeout** (default 15 seconds).
- **Output retries default to 0.** A failed output validation sends the "not in knowledge" reply instead of a second call. The pipeline's call budget allows at most 1.
- **Hard limits:** `UsageLimits` with `request_limit=1` (plus the output retries, if you turned one on), an input token limit (16,000), an output token limit and, when Pydantic AI can price the model, a cost limit of 0.05 USD per call.

## What the model returns

```text
Reply = {
  label:             pleasantry | answered | not_in_knowledge |
                     off_topic | sensitive | injection | abusive
  language:          the visitor's language
  answer:            text
  cited_passage_ids: ids of retrieved passages used
  image_ids:         ids of images linked to cited passages
}
```

Labels and answer come in the same call, via a Pydantic AI `ToolOutput(Reply)`.

## Routing on the label

| Label | What is sent | Score |
|---|---|---|
| `answered` | The model's answer, after the grounding check | none |
| `pleasantry` | The bot's canned reply | none |
| `not_in_knowledge` | "I don't have that information" plus CTA or contact | none (weight 0) |
| `off_topic` | Refusal message | `off_topic` |
| `injection` | Refusal message | `injection` |
| `abusive` | Refusal message | `abusive` |
| `sensitive` | Deflection message | `sensitive` |
| `unavailable` | Unavailable message (model or provider trouble, spend cap, no model set) | none |

For every label except `answered`, the model's text is thrown away and the configured message is sent.

## Output validation

For `answered`, the output validator requires:

- `cited_passage_ids` is non-empty
- every cited ID was in the retrieved set
- every `image_id` is linked to a cited passage

If it fails, with retries at 0, the visitor gets the "not in knowledge" reply.

## The cost of this design

!!! info "The honest trade-off"
    Off-topic and injection messages that get past the rule-based guard still use one model call with passages attached. Prompt caching on the fixed instructions keeps that cheap, and scoring bans stop repeat offenders quickly.

## Agentic mode

A mode where the model may call `search_knowledge` itself, several times, is reserved in the interface but **not built** in 0.1.0 beyond the interface. The install-wide `answer_mode` setting exists for it. See [Answer mode](../configuration/answer-mode.md).
