# Answer mode

An install-wide setting (`answer_mode` in the `settings` table, shown on the dashboard **Settings** page). The settings key is `answer_mode` and the accepted values are `single_pass` (default) and `two_pass`.

| Mode | Status in 0.1.0 | Behaviour |
|---|---|---|
| `single_pass` | **Default, built** | Retrieve on the server, then exactly one model call. The judge adds a call only when the grounding check flags something. Thinking off. |
| agentic (`two_pass` in the admin API enum) | Interface only, not read by the pipeline | The model may call `search_knowledge` itself, several times. Reserved for later and off by default. |

```mermaid
flowchart LR
    subgraph SP["single_pass (default)"]
        direction TB
        S1["Server retrieves"] --> S2["1 model call"]
        S2 --> S3["Cheap check"]
        S3 -.->|"only if flagged"| S4["Judge call"]
    end
    subgraph AG["agentic (reserved)"]
        direction TB
        A1["Model decides what to search"] --> A2["Search tool call"]
        A2 --> A1
        A1 --> A3["Answer"]
    end
```

## Consequences of single pass

- Models that **cannot** disable reasoning (`gpt-5`, o-series, `gpt-oss`, Gemini 2.5 and Gemini 3) are refused: a bot cannot be saved with one, and one that reaches the pipeline gives the `unavailable` reply.
- Latency is one model round trip, usually well under two seconds on a small model.
- Cost per message is predictable: one input of about `system + passages + history + message`, and a short output.

See [Single-pass answering](../concepts/single-pass-answering.md) and [Thinking off](../providers/thinking-off.md).

!!! note "Naming"
    The admin API schema names the two values `single_pass` and `two_pass`. In the product language, the second is the agentic mode. Treat any value other than `single_pass` as unsupported in 0.1.0. The pipeline always runs in single-pass mode, whatever the setting says.
