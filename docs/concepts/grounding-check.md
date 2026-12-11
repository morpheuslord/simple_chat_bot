# Grounding check

A model can sound sure and still be wrong. The grounding check makes sure every `answered` reply is backed by the passages it cited. It runs with **no model call first**.

```mermaid
flowchart TD
    A["answered reply"] --> S["Split into sentences<br/>skip pleasantry and CTA sentences"]
    S --> C1{"Each sentence similar enough<br/>to a cited passage?"}
    C1 -->|no| FLAG["Flagged"]
    C1 -->|yes| C2{"Shares enough content words?"}
    C2 -->|no| FLAG
    C2 -->|yes| C3{"Hard facts all present<br/>in cited passages or bot config?"}
    C3 -->|no| FLAG
    C3 -->|yes| C4{"Sensitivity scan clean?"}
    C4 -->|no| FLAG
    C4 -->|yes| PASS["Send the answer"]
    FLAG --> J["Judge agent"]
```

## The four checks

1. **Sentence similarity.** Each remaining sentence must be similar enough to at least one cited passage by embedding similarity (local model, cosine of at least 0.55).
2. **Word overlap.** It must also share enough content words with that same passage (at least 35 percent of its content words).
3. **Hard facts.** Numbers, percentages, prices, versions, dates, URLs, emails, product and feature names must appear in the cited passages, or in the bot's own config (for example the contact address). Markdown link targets are read from the raw answer and checked the same way. A link or URL that could lead somewhere other than it looks is never supported, whatever the passages say: userinfo before the host (`https://good.com@evil.com`), quotes, backticks, `<`, `>`, backslashes or whitespace inside it, or a scheme other than `http`, `https` and `mailto`. Its sentence fails like any other unsupported one.

A ```` ```mermaid ```` diagram counts as one "sentence": its labels (node text, edge labels, messages, notes), one per full stop, go through all three checks, and its syntax (diagram kind, arrows, single-letter node ids) is ignored. The whole answer, diagram source included, still goes through the sensitivity scan. See [Diagrams in answers](single-pass-answering.md#diagrams-in-answers).
4. **Sensitivity scan.** Secret-like patterns (keys, tokens, private IPs, internal hostnames, file paths, stack traces), vulnerability language (CVE, exploit, bypass, misconfiguration and so on) and the bot's restricted keywords.

## The judge

If anything is flagged, a cheap **judge agent** reviews the reply (the bot's `models.judge`, or the answer model when none is set; output capped at 200 tokens). It returns structured output `{verdict, problem_sentences}`. If the judge cannot be built or fails, the visitor gets the conservative reply: the deflection when the sensitivity scan flagged it, else "not in knowledge".

| Verdict | Result |
|---|---|
| `ok` | Send the answer |
| `unsupported` | Drop the problem sentences if the rest still answers the question. Otherwise send the "not in knowledge" reply |
| `sensitive` | Send the deflection message |

```mermaid
stateDiagram-v2
    [*] --> CheapCheck
    CheapCheck --> Sent: all clear
    CheapCheck --> Judge: flagged
    Judge --> Sent: ok
    Judge --> Trimmed: unsupported
    Trimmed --> Sent: rest still answers
    Trimmed --> NotInKnowledge: nothing useful left
    Judge --> Deflected: sensitive
    Sent --> [*]
    NotInKnowledge --> [*]
    Deflected --> [*]
```

## Non-English answers

Non-English answers **always** go to the judge, judged by the answer's language label and by how much of it is plain ASCII letters. The local embedding model is English-only and cannot compare them to the sources. If the local embedding step itself fails, the answer goes to the judge too.

## Why this shape

- Most answers are fine. A free check on every reply keeps the common path to one model call.
- A second model call happens only when there is a reason.
- Thresholds are tuned against test cases. Use [test sets](../dashboard/test-sets.md) to verify behaviour after you change a model or prompt.

## Cost implication

The judge call is recorded as the `judge` stage in `stage_usage`. A bot with many flagged replies will show a higher judge share in [Cost analysis](../dashboard/cost-analysis.md). A very high share usually means the knowledge base is thin or the answer model is paraphrasing too freely. See [Writing good knowledge](../knowledge/writing-knowledge.md).
