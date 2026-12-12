# Flows

Sequence and state diagrams for everything that moves through the system, in the order a visitor (or an operator) meets it.

## A visitor's journey

```mermaid
flowchart LR
    A["Page load<br/>loader + iframe"] --> B["Embed page checks"]
    B --> C["Challenge, Turnstile,<br/>session key"]
    C --> D["Chat message gates"]
    D --> E["Answer pipeline"]
    E --> F["Images and<br/>signed media"]
    D -.-> G["Ban escalation"]
    C -.-> H["Session lifecycle"]
```

| Flow | Page |
|---|---|
| Page load, loader script, iframe | [Page load and iframe](page-load.md) |
| What the embed page verifies | [Embed page checks](embed-checks.md) |
| Challenge, Turnstile, verify, session key | [Challenge and session key](challenge-and-session.md) |
| Every gate a chat message passes | [Chat message gates](chat-gates.md) |
| Input guard, retrieval, one call, routing, grounding, judge | [Answer pipeline](answer-pipeline.md) |
| Image display with signed URLs | [Images and signed media](images.md) |
| Score to temporary to permanent ban | [Ban escalation](ban-escalation.md) |
| Session states | [Session lifecycle](session-lifecycle.md) |

## An operator's journey

| Flow | Page |
|---|---|
| Upload or crawl, convert, OCR, chunk, screen, embed, review | [Ingestion](ingestion.md) |
| Dashboard login with password, TOTP and CSRF | [Admin login](admin-login.md) |
| From "release published" to images and assets | [Release pipeline](release-pipeline.md) |
| From `docker compose up -d` to a running stack | [Compose deploy](compose-deploy.md) |

## Reading the diagrams

- Participants named `Browser` and `Widget` are inside the visitor's browser. The widget is the code in the iframe.
- `Gateway` means the public API's request checks. `Pipeline` means the answer pipeline.
- Steps marked `alt` are failure branches. Every failure ends in a coarse code and, where relevant, a score. See [Public API errors](../api/public.md#errors).
