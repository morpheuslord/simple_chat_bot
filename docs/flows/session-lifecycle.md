# Session lifecycle

A session is the server's memory of one verified visitor tab.

```mermaid
stateDiagram-v2
    [*] --> NoSession
    NoSession --> Challenging: visitor opens chat
    Challenging --> NoSession: challenge expires (120 s) or verify fails
    Challenging --> Active: verify succeeds
    Active --> Active: message accepted, idle timer reset
    Active --> Expired: 10 min idle
    Active --> Expired: 30 min absolute
    Active --> BudgetSpent: message budget used (default 10)
    Active --> Throttled: score reaches the throttle threshold (20)
    Throttled --> Challenging: forced re-verify
    Active --> Revoked: address banned (requests answer 403 blocked)
    BudgetSpent --> Challenging: widget re-verifies
    Expired --> Challenging: widget re-verifies on next message
    Revoked --> [*]
    Active --> Closed: tab closed, sessionStorage cleared
    Closed --> [*]
```

## Timeline of a typical session

```mermaid
sequenceDiagram
    participant V as Visitor
    participant W as Widget
    participant S as Server
    V->>W: Open chat
    W->>S: challenge, verify
    S-->>W: session key, 10 messages
    loop up to 10 messages
        V->>W: Message
        W->>S: chat with X-Seq 1, 2, 3 ...
        S-->>W: reply, messages_left
    end
    V->>W: Message 11
    W->>S: chat
    S-->>W: 401 reverify
    W->>S: challenge, verify (new session)
    S-->>W: new session key
    W->>S: chat with X-Seq 1
    S-->>W: reply
```

!!! note "The sequence restarts"
    A new session starts `X-Seq` at 1 again. Conversation history is tied to the session, so a re-verify starts with an empty history.

## Lifetimes

| Item | Default | Meaning |
|---|---|---|
| Idle timeout | 10 minutes | No messages for 10 minutes ends the session |
| Absolute timeout | 30 minutes | A session never lives longer than this |
| Message budget | 10 | Messages before a re-verify is forced |
| Challenge | 120 seconds | Time to solve Turnstile |
| Embed ticket | 10 minutes | Time between page load and starting a challenge |
| Signing key | rotates every 24 hours | A retired key still verifies for 25 hours (24 h plus 1 h grace) |

## Where the key lives

In the iframe's own `sessionStorage`, not in a cookie. Browsers partition it per host site and per tab, so:

- the host page cannot read it
- navigating between host pages in the same tab keeps the conversation going
- closing the tab ends the session on the client (the server entry expires on its own)

## Binding

A session key is valid only with the same **IP hash** and **UA hash** it was issued for, and only for its own bot. Moving a key to another network fails with `401 reverify`. A different user agent fails the same way and adds a header-mismatch score. A key replayed against another bot or session record adds a tampering score.

## What is kept per session in Redis

`session:{sid}` (one hash: bot, IP hash, UA hash, parent origin, created and last-seen times, last sequence number and messages left) and `session:{sid}:hist` (last K turns). Both share the session TTL. See [Redis keyspace](../architecture/redis-keyspace.md).
