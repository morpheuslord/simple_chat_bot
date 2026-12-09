# Page load and iframe

What happens from the moment a visitor opens your site until the chat bubble appears.

```mermaid
sequenceDiagram
    autonumber
    actor V as Visitor
    participant B as Browser
    participant H as Host site on Vercel
    participant C as Chat server api-public
    V->>B: Open https://www.company.com
    B->>H: GET /
    H-->>B: HTML with the loader script tag
    B->>C: GET /loader.js
    C-->>B: Static loader (no secrets)
    Note over B: Loader reads data-bot and adds a bubble-sized iframe
    B->>C: GET /embed/b_xxx?mode=bubble (Sec-Fetch-Dest iframe, Referer)
    C-->>B: Embed HTML + CSP frame-ancestors + scb-config JSON
    B->>C: GET /static/widget/widget.js and widget.css
    C-->>B: Versioned, immutable assets
    Note over B: Widget checks ancestorOrigins and referrer, draws the bubble
    V->>B: Clicks the bubble
    B->>B: iframe posts scb:open to parent
    B->>B: Loader resizes iframe to panel size
```

## The loader tag

```html
<script src="https://chat.example.com/loader.js" data-bot="b_xxxx" async></script>
```

The loader:

- holds no secrets and makes no network calls of its own
- reads `data-bot` (and the optional `data-position="left"`) and refuses an invalid bot id or a script URL that is not `https` (plain `http` only for `localhost` and `127.0.0.1`)
- creates one iframe pointing at `/embed/{public_id}?mode=bubble`, bubble-sized, fixed to the bottom corner
- resizes the iframe between closed (80 px bubble) and open (up to 392 px wide, 680 px high, full screen on narrow viewports)
- accepts only `scb:open`, `scb:close` and `scb:resize` messages from the iframe's **exact origin**, and only from its own iframe

The bubble button is not drawn by the loader. The widget inside the iframe draws it (and the panel), so the host page never sees them.

## Bubble mode and panel mode

| Mode | When | Behaviour |
|---|---|---|
| `bubble` | The loader opens the iframe with `?mode=bubble` | The iframe starts bubble-sized and the widget asks the parent to resize it when opened |
| `panel` | A plain `<iframe>` embed omits the parameter | The chat fills the iframe |

The server ignores the `mode` parameter. The widget reads it from its own URL.

## postMessage protocol

```mermaid
sequenceDiagram
    participant P as Parent page loader
    participant I as Iframe widget
    Note over I: Visitor clicks the bubble inside the iframe
    I->>P: scb:open
    I->>P: scb:resize height
    I->>P: scb:close
    Note over P,I: Both sides check the other's exact origin
```

| Direction | Message |
|---|---|
| iframe to parent | `{"type":"scb:open"}`, `{"type":"scb:close"}`, `{"type":"scb:resize","height":int}` |
| parent to iframe | `{"type":"scb:toggle"}`. The widget accepts it, but the 0.1.0 loader never sends it. |

## Nothing happens until the chat opens

Loading the loader and the embed page does **not** start verification. Challenge and Turnstile start only when the visitor first opens the chat. Browsing the host site never touches challenge rate limits or scores. See [Challenge and session key](challenge-and-session.md).

## Iframe-only embedding

For hosts that allow no script, a plain iframe works:

```html
<iframe src="https://chat.example.com/embed/b_xxxx"
        style="border:0;width:380px;height:560px"
        title="Chat"></iframe>
```

There is no bubble, and the chat fills the iframe. The same source lock applies. See [Embedding on your site](../getting-started/embedding.md).
