# Chat message gates

Every `POST /v1/chat` passes a fixed list of gates before the answer pipeline sees the message. Failures return a coarse error code and, where it makes sense, add score.

```mermaid
flowchart TD
    REQ["POST /v1/chat"] --> G1{"CF-Connecting-IP present?"}
    G1 -->|no| X1["reject"]
    G1 -->|yes| G2{"Content-Type JSON, body at most 2 KB?"}
    G2 -->|no| X2["400 bad_request + protocol violation"]
    G2 -->|yes| G3{"Exactly message string, strict schema?"}
    G3 -->|no| X2
    G3 -->|yes| G4{"Origin is chat domain, Sec-Fetch-Site same-origin?"}
    G4 -->|no| X3["403 blocked + header mismatch"]
    G4 -->|yes| G5{"Session key valid? signature, expiry, kid"}
    G5 -->|no| X4["401 reverify + tampering"]
    G5 -->|yes| G6{"Session exists, ip hash and ua hash match, bot matches?"}
    G6 -->|no| X4
    G6 -->|yes| G7{"X-Seq equals last plus 1?"}
    G7 -->|no| X5["401 reverify + replay or bad sequence"]
    G7 -->|yes| G8{"Message budget left?"}
    G8 -->|no| X4
    G8 -->|yes| G9{"Score below block threshold, address not banned?"}
    G9 -->|no| X6["403 blocked"]
    G9 -->|yes| G10{"Per-IP and per-bot rates ok, spend cap not reached?"}
    G10 -->|rate| X7["429 slow_down + rate limit event"]
    G10 -->|cap| X8["503 unavailable"]
    G10 -->|ok| PIPE["Answer pipeline"]
```

## The gates in order

| # | Gate | Failure | Score event |
|---|---|---|---|
| 1 | Trusted IP header present | reject | none |
| 2 | `Content-Type: application/json`, body 2 KB or less | `400 bad_request` | protocol violation |
| 3 | Body is exactly `{"message": "<str>"}` (strict model, `extra="forbid"`) | `400 bad_request` | protocol violation |
| 4 | `Origin` is the chat domain itself and `Sec-Fetch-Site: same-origin` | `403 blocked` | header or origin mismatch |
| 5 | Session key signature, expiry, `kid` | `401 reverify` | tampering (10) when the signature is wrong |
| 6 | Session exists, IP hash and UA hash match, bot matches | `401 reverify` | tampering or failed verification |
| 7 | `X-Seq` is exactly last plus 1 (atomic in Redis) | `401 reverify` | replay or bad sequence (10) |
| 8 | Message budget left | `401 reverify` | none |
| 9 | Score under the block threshold, address not banned | `403 blocked` | none |
| 10 | Per-IP rate, per-bot rate, per-bot spend cap | `429 slow_down` or `503 unavailable` | rate limit (3) for rates |

!!! info "Coarse errors only"
    Responses never say which check failed. A client sees `reverify`, `slow_down`, `blocked`, `unavailable` or `bad_request`. This stops an attacker from probing the gates one at a time.

## The sequence check, up close

```mermaid
sequenceDiagram
    participant A as Request A X-Seq 5
    participant B as Request B X-Seq 5
    participant R as Redis
    Note over R: last accepted = 4
    A->>R: Compare and advance 4 to 5
    B->>R: Compare and advance 4 to 5
    R-->>A: ok
    R-->>B: refused (already 5)
    Note over B: 401 reverify and a 10 point score event
```

Two parallel requests with the same sequence number cannot both pass, because the compare-and-advance happens atomically in Redis. A replay of an old request fails for the same reason. This is the main defence against parallel flooding with a single key.

## Full sequence of one accepted message

```mermaid
sequenceDiagram
    autonumber
    participant W as Widget
    participant G as Gateway
    participant R as Redis
    participant P as Pipeline
    participant DB as Postgres
    W->>G: POST /v1/chat (Bearer key, X-Seq n, message)
    G->>G: Schema, size, origin, signature
    G->>R: Atomic: seq check, budget, rates, score, ban, spend cap
    R-->>G: all pass
    G->>P: ChatTurn (bot, session, message, history)
    P-->>G: ChatReply (text, label, images, events, usage)
    G->>R: Apply scoring events, spend, history
    G->>DB: Write requests row and stage_usage rows
    G-->>W: reply, label, images, messages_left, notice
```
