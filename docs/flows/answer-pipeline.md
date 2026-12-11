# Answer pipeline

From an accepted message to a reply. All model work goes through Pydantic AI. Any stage can end the request with a canned reply.

```mermaid
flowchart TD
    IN["ChatTurn"] --> G["1. Input guard<br/>normalise, detect, pleasantry"]
    G -->|pleasantry| PL["Canned reply, zero-cost usage row"]
    G -->|obvious manipulation| RF["Refusal, score event"]
    G -->|ok| RE["2. Retrieve<br/>hybrid search, approved only"]
    RE --> CALL["3. One model call<br/>label + answer + citations"]
    CALL --> VAL{"4. Output valid?"}
    VAL -->|no| NK["not_in_knowledge reply"]
    VAL -->|yes| RT{"5. Route on label"}
    RT -->|answered| GC["6. Grounding check"]
    RT -->|not_in_knowledge| NK
    RT -->|off_topic, injection, abusive| RF
    RT -->|sensitive| DF["Deflection"]
    GC -->|clean| OK["Send answer"]
    GC -->|flagged| J["7. Judge agent"]
    J -->|ok| OK
    J -->|unsupported| TR["Trim or not_in_knowledge"]
    J -->|sensitive| DF
    OK --> U["8. Record usage and cost"]
    PL --> U
    RF --> U
    NK --> U
    DF --> U
    TR --> U
```

## Answer cache

A session's **first** message can be answered from Redis instead of the model. The cache sits after every gate: the gateway checks (session, Turnstile, rate limits, bans), the input guard and the spend cap all run first, so a banned, throttled or capped visitor never gets a cached answer. A hit skips only the answer call and the judge; abuse scoring, the request log and usage recording still run.

```mermaid
flowchart TD
    G["Gates, input guard, spend cap"] --> F{"First message,<br/>cache on, not a test run?"}
    F -->|no| RE["Retrieve"]
    F -->|yes| EX{"Exact match<br/>(normalised question)"}
    EX -->|hit| HIT["Cached reply, $0 usage row<br/>logged with cache_hit"]
    EX -->|miss| RE
    RE --> SEM{"Near-duplicate?<br/>cosine >= threshold,<br/>retrieval's own vector"}
    SEM -->|hit| HIT
    SEM -->|miss| CALL["Answer call, grounding, judge"]
    CALL --> ST{"answered and grounding<br/>passed without the judge?"}
    ST -->|yes| SAVE["Store for next time"]
```

- **Exact match** normalises the question (Unicode NFKC, casefold, collapsed whitespace, punctuation trimmed at both ends) and looks it up by SHA-256 before retrieval, so a hit costs no database query.
- **Near-duplicate** compares the question vector retrieval already computed against at most `max_entries` stored vectors (brute force). Each process keeps a copy of a bot's vectors and reloads it only when that bot's cache changes, so a miss adds about a millisecond.
- **Stored:** only `answered` replies the grounding check passed by itself, for a first message, exactly as sent (text and images). Never fixed replies, refusals, deflections, `not_in_knowledge`, errors, or anything the judge looked at. Follow-ups are never looked up or stored, because they depend on the conversation.
- **Invalidation:** every key includes a per-bot generation, bumped when knowledge changes, when the bot is saved and on **Clear cache**, plus a fingerprint of the bot's config, so changes take effect at once. Entries also expire after `ttl_hours` (capped by `RETENTION_DAYS`).
- **Failures:** a Redis problem is logged and treated as a miss; the model answers as usual.
- A hit records an `answer` usage row with no model and $0, and the request's `details` get `cache_hit`, `cache_match` (`exact` or `semantic`) and `cache_similarity`. The Requests page shows a "cached" badge. Test runs and the playground never use the cache.

## Detailed sequence

```mermaid
sequenceDiagram
    autonumber
    participant G as Gateway
    participant IG as InputGuard
    participant RV as Retriever
    participant DB as Postgres
    participant AG as Answer agent
    participant LLM as Provider
    participant GC as GroundingChecker
    participant JD as Judge agent
    G->>IG: message
    IG->>IG: NFKC, strip control and zero-width, collapse space, length cap
    IG->>IG: Rules: role tags, ignore-previous, prompt requests, blobs, code, URLs
    alt pleasantry
        IG-->>G: canned reply (no model call)
    else manipulation detected
        IG-->>G: refusal + injection event (no model call)
    else clean
        IG->>RV: message + previous visitor turn
        RV->>DB: vector + full text, approved only, top 6
        DB-->>RV: passages with ids, linked image ids
        RV->>AG: passages, topic summary, history, message
        AG->>LLM: ONE call, thinking off, ToolOutput(Reply)
        LLM-->>AG: label, language, answer, cited ids, image ids
        AG->>AG: Validate citations and images
        alt label answered
            AG->>GC: answer + cited passages
            alt flagged
                GC->>JD: answer + passages
                JD->>LLM: judge call (cheap model)
                LLM-->>JD: verdict, problem sentences
                JD-->>G: send, trim, not in knowledge, or deflect
            else clean
                GC-->>G: send answer
            end
        else other label
            AG-->>G: configured message (model text discarded)
        end
    end
```

## Stage by stage

### 1. Input guard (no model call)

- Unicode NFKC normalisation, strip control and zero-width characters, collapse whitespace, enforce the length cap (the bot's `max_message_chars`, default 500). The gateway refuses over-long messages before they get here, so a message that is still too long (for example after normalisation) is answered with the refusal text and scored as a protocol violation.
- Rule-based detectors: role or system tags, "ignore previous instructions" phrases, requests for the prompt, persona switches ("you are now", "jailbreak"), long base64 or hex blobs, code blocks, more than three URLs. There are built-in rules plus a per-bot list (`extra_injection_patterns`, regular expressions; an invalid one is matched as plain text).
- A simple pleasantry matcher that returns the bot's canned reply with no model call.

### 2. Retrieve

Hybrid search over `approved` chunks with the current message plus the previous visitor turn. Returns the top 6 passages with IDs, and the IDs of approved images linked to them. Query embedding is a recorded stage (`embed_query`) at zero provider cost. Each passage also carries its place in the vector and full-text lists, which the dashboard's retrieval preview shows. A hit is widened to its heading section, built at question time from the approved chunks with exactly its heading path on the same page (never from text stored at ingestion, so held or excluded chunks never come along), and the light [knowledge graph](../knowledge/ontology.md) may add up to 4 approved passages (entities the question names, pages a top hit links to); `via` says which. The local embedding model loads on the first message after a start.

### 3. One model call

The model receives the instructions (persona, purpose, sales CTAs, restricted topics, deflection rule, "answer only from these passages", "reply in the visitor's language"), the passages, the topic summary, the recent turns and the message. The passages and the message are quoted as **data**, never as instructions.

### 4. Output validation

For `answered`: citations non-empty and a subset of retrieved IDs, and images linked to cited passages. Default output retries are 0, so a failure sends the "not in knowledge" reply (not scored, because the visitor did not cause it).

### 5. Routing

See the table in [Single-pass answering](../concepts/single-pass-answering.md#routing-on-the-label). Only `answered` keeps the model's text.

### 6 and 7. Grounding check and judge

See [Grounding check](../concepts/grounding-check.md).

A ```` ```mermaid ```` diagram in the answer is checked as one unit by its labels, and dropped whole if the judge rejects it. See [Diagrams in answers](../concepts/single-pass-answering.md#diagrams-in-answers).

### 8. Usage recording

Every stage writes a `stage_usage` row: stage, provider, model, input, output and cache tokens, model requests, tool calls, cost and latency. Pleasantries and rule-based refusals record a **zero-cost row** with provider kind `none`, and the query embedding records one with provider kind `local`, so cost per message includes the cheap paths. A run that hit a limit is still counted.

## Errors and timeouts

| Situation | Result | Score |
|---|---|---|
| Provider error or timeout | `unavailable` message (fallback model tried first, if configured) | none |

All of these are `200` replies from `POST /v1/chat` with `"label": "unavailable"`, not HTTP errors.
| Output validation failure | `not_in_knowledge` reply | none |
| Daily spend cap reached, no answer model configured, model refused or provider disabled, retrieval failure | `unavailable` message | none |
| Per-call limit hit (16,000 input tokens, 0.05 USD when the model is catalog-priced, output token cap) | `unavailable` message | none |

## Test mode

The dashboard's [Model playground](../dashboard/playground.md) and test sets run the **same** pipeline (built by the same `AnswerPipelineAssembly` as the public app) with optional per-stage model overrides, skip gateway checks (the admin is signed in), return the full trace, and record usage as test spend (`is_test`).

## Conversation history

The last K turns (the bot's `history_turns`, default 4) are kept per session in Redis as plain pairs of the visitor's message and the reply that was sent. They are turned into Pydantic AI messages when the next message arrives, sanitised (only plain text turns survive) and trimmed to K pairs. They are deleted when the session ends. Durable copies exist only in the request log, under retention.
