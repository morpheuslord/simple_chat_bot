# Screening and review queue

Before the bot can use a chunk or an image, it is screened for sensitive content. Flagged items are **held** until a person decides.

```mermaid
flowchart TD
    I["Chunk or image text"] --> R["Rule scan<br/>SensitivityScanner<br/>no model call"]
    R --> D{"Flagged?"}
    D -->|no, text| AP["approved"]
    D -->|yes| HE["held with reasons"]
    I -->|"image"| IMG["always held"]
    HE --> Q["Review queue"]
    IMG --> Q
    Q -->|approve| AP
    Q -->|exclude| EX["excluded"]
```

## What screening looks for

| Category | Examples |
|---|---|
| Secret-like patterns | API keys, tokens, private keys, passwords |
| Network details | Private IP ranges, internal hostnames |
| Paths and traces | File paths, stack traces |
| Vulnerability language | CVE ids, exploit, bypass, misconfiguration |
| Your own words | The bot's restricted topics and patterns |
| Bot-specific extras | The bot's restricted topics and restricted patterns, matched as regular expressions (an invalid or risky one is matched as plain text) |

Screening is rule-based only. No model is called, so it costs nothing. Text beyond 200,000 characters is not scanned and flags the item instead, so padding cannot hide something. The same rules also run on answers at reply time (see [Grounding check](../concepts/grounding-check.md)).

## States

| State | Bot can use it | How it gets there |
|---|:---:|---|
| `approved` | yes | Passed screening, or an admin approved it |
| `held` | no | A chunk flagged by screening, or any image |
| `excluded` | no | An admin removed it |

A source with any held chunk, or with any image, finishes as `needs_review`. It settles to `ready` when its held items are resolved.

## The review queue

For each held item you see the text or image, where it came from (source, page), and **why** it was held. Choose:

- **Approve**: the bot may now use it.
- **Exclude**: the bot never will. You can re-include it later.

Bulk actions handle up to 500 items per call. Items are listed oldest first. Every decision also rebuilds the bot's topic summary from the approved chunks.

## Review checklist

- A password that appears in a document: **exclude**, and rotate that password.
- A phrase like "bypass" in marketing copy ("bypass the old workflow"): **approve**.
- A screenshot with a hostname in it: **exclude**, or re-upload a cleaned version.
- A roadmap slide marked confidential: **exclude**.

!!! warning "Screening is a net, not a guarantee"
    It finds patterns, not meaning. A sentence that says "the admin panel has no rate limit" matches no pattern. The real control is deciding what to upload. Do not upload documents you would not publish.

## After changing the rules

Changing a bot's restricted topics or patterns does not re-screen existing chunks. **Re-ingest** the source to apply new rules.
