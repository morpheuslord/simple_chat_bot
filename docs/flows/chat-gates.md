# Chat message gates

Every `POST /v1/chat` passes a fixed list of gates before the answer pipeline sees the message. Failures return a coarse error code and, where it makes sense, add score.

```mermaid
flowchart TD
    REQ["POST /v1/chat"] --> G1{"Exactly one valid<br/>CF-Connecting-IP?"}
    G1 -->|no| X1["400 bad_request, no score"]
    G1 -->|yes| G2{"Address banned?"}
    G2 -->|yes| X6["403 blocked"]
    G2 -->|no| G3{"Origin is the chat origin and<br/>Sec-Fetch-Site same-origin?"}
    G3 -->|no| X2["400 bad_request + header mismatch"]
    G3 -->|yes| G4{"Session key present, signed,<br/>unexpired, same ip and ua hash?"}
    G4 -->|no| X4["401 reverify<br/>(+ tampering or header mismatch when forged)"]
    G4 -->|yes| G5{"X-Seq is one positive integer?"}
    G5 -->|no| X3["400 bad_request + tampering"]
    G5 -->|yes| G6{"JSON, 2 KB or less,<br/>exactly message, bot max length?"}
    G6 -->|no| X5["400 bad_request + protocol violation"]
    G6 -->|yes| G7{"Bot enabled?"}
    G7 -->|no| X8["503 unavailable"]
    G7 -->|yes| G8{"Throttle, per-address and<br/>per-bot rates ok?"}
    G8 -->|no| X7["429 slow_down<br/>(+ rate limit event, except per-bot)"]
    G8 -->|yes| G9{"Session advance: X-Seq is last + 1,<br/>budget left, not expired?"}
    G9 -->|no| X9["401 reverify<br/>(+ tampering for bad sequence)"]
    G9 -->|yes| PIPE["Answer pipeline"]
    PIPE --> CAP["Spend cap or provider failure:<br/>200 with the unavailable message"]
```

## The gates in order

| # | Gate | Failure | Score event |
|---|---|---|---|
| 1 | Exactly one valid `CF-Connecting-IP` | `400 bad_request` | none (there is no visitor to score) |
| 2 | Address not banned | `403 blocked` | none |
| 3 | `Origin` is the chat origin itself and `Sec-Fetch-Site: same-origin` | `400 bad_request` | header mismatch (5) |
| 4 | `Authorization: Bearer <session key>`: shape, signature, expiry, `kid` | `401 reverify` | none when the key is missing or expired. Tampering (10) when the shape or signature is wrong |
| 5 | Key's IP hash and UA hash match this request | `401 reverify` | none for a changed IP. Header mismatch (5) for a changed user agent |
| 6 | `X-Seq` appears once and is a positive integer | `400 bad_request` | tampering (10) |
| 7 | `Content-Type: application/json`, body 2 KB or less, body is exactly `{"message": "<str>"}` (strict model, `extra="forbid"`) | `400 bad_request` | protocol violation (5) |
| 8 | Bot exists and is enabled | `503 unavailable` | none |
| 9 | Message no longer than the bot's `max_message_chars` | `400 bad_request` | protocol violation (5) |
| 10 | Rates: one message per throttle interval while throttled, per-address messages, per-bot messages per minute | `429 slow_down` with `Retry-After` | rate limit (3) for the first two. The per-bot limit is not the visitor's fault and is not scored |
| 11 | Session advance (one atomic Redis step): `X-Seq` is exactly last plus 1, session bound to this bot, IP hash and UA hash, message budget left, idle and absolute lifetime, not older than a forced re-verify | `401 reverify` | tampering (10) for a bad sequence or a binding mismatch. None for expiry, exhausted budget or a forced re-verify |
| 12 | The bot still allows the page the session was created for | `503 unavailable` | none |

!!! info "Coarse errors only"
    Responses never say which check failed. A client sees `reverify`, `slow_down`, `blocked`, `unavailable` or `bad_request`. This stops an attacker from probing the gates one at a time.

!!! note "A refusal can turn into a ban"
    Every refusal that carries a score is recorded and added to the address's score. If that crosses the ban threshold and the address has enough hard or medium evidence (see [Scoring and bans](../concepts/scoring-and-bans.md#how-a-ban-is-decided)), the same response becomes `403 blocked` with a `Retry-After` and the ban's `reference`.

!!! note "Spend cap and provider trouble"
    These are not gates. They are decided inside the pipeline, after every gate above has passed. The reply is `200` with the bot's `unavailable` message and `"label": "unavailable"`. No score is added.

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
    G->>G: IP, ban, origin, key signature, schema, size
    G->>R: Rate counters
    G->>R: Atomic session advance: seq, budget, expiry, binding
    R-->>G: all pass
    G->>P: ChatTurn (bot, session, message, history)
    P-->>G: ChatReply (text, label, images, events, usage)
    G->>R: Apply scoring events, store this turn in the session history
    G->>DB: Write requests row and stage_usage rows
    G-->>W: reply, label, images, messages_left, notice
```
