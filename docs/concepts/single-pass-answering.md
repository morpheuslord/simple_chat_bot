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

A ```` ```mermaid ```` block that was opened but never closed is cut off before these checks (the text before it is kept). An answer that was only an unclosed diagram has no text left and fails like any empty answer.

## Diagrams in answers

When the bot's `diagrams` setting is on (the default), the answer prompt gains rule 8: the model may add **one** small Mermaid diagram when a flow, a sequence of steps, an architecture or a comparison from the passages is clearly easier to follow as a picture. The rules it gets:

- every node and label must come from the cited passages, exactly like text;
- only `flowchart` (TD or LR), `sequenceDiagram` or `stateDiagram-v2`;
- at most 12 nodes and 15 lines, single-letter node ids with short plain labels;
- no links or URLs, HTML, `click`/`call`/`href`/`style`/`classDef`/`linkStyle`/`class` statements, `%%` comments, `%%{init}%%` directives or `---` front matter;
- always close the block, and the diagram counts toward the answer's character limit.

With the setting off the rule is simply not in the prompt.

**Grounding.** A diagram is one unit for the [grounding check](grounding-check.md): it is checked by its labels (node text, edge labels, messages, notes), never by its syntax, so `TD`, arrows or node ids are not "missing facts", while an invented step, number or product name inside a label is caught like any sentence. The judge sees the labels marked as a diagram; if it rejects them, the **whole** diagram is dropped and the rest of the answer kept.

**Output budget.** The default `max_output_tokens` (400) fits a short answer plus a 12-node diagram. The reply is one structured tool call, so a call that runs out of tokens is invalid as a whole and becomes the "not in knowledge" reply: a half-written diagram never reaches the visitor. If diagrams are often wanted, raise `max_output_tokens` a little (for example to 600).

**Drawing.** The widget draws closed blocks only, inside the iframe, with the hardening described in the [threat model](threat-model.md#diagrams-in-the-chat-iframe). Anything it refuses or cannot draw stays visible as plain text.

## The cost of this design

!!! info "The honest trade-off"
    Off-topic and injection messages that get past the rule-based guard still use one model call with passages attached. Prompt caching on the fixed instructions keeps that cheap, and scoring bans stop repeat offenders quickly.

## Agentic mode

A mode where the model may call `search_knowledge` itself, several times, is reserved in the interface but **not built** in 0.1.0 beyond the interface. The install-wide `answer_mode` setting exists for it. See [Answer mode](../configuration/answer-mode.md).
