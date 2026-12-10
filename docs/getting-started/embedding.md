# Embedding on your site

The host site adds **one script tag**. It needs no backend and holds no secret, so a static site on Vercel works.

## The loader tag

```html
<script src="https://chat.example.com/loader.js" data-bot="b_xxxx" async></script>
```

Replace `chat.example.com` with your `CHAT_DOMAIN` and `b_xxxx` with the bot's public ID.

The chat sits in the bottom corner chosen for the bot in the dashboard (**Bots → Look → Launcher → Position**), at the distance set there. To pin it to one corner on a particular site whatever the bot says, add `data-position="left"` or `data-position="right"` to the tag; the attribute wins over the bot's setting. Leave it out to let the dashboard decide, so a change there needs no change to your pages.

=== "Plain HTML"

    Put the tag before `</body>` on every page that should show the bubble.

    ```html
    <body>
      ...
      <script src="https://chat.example.com/loader.js" data-bot="b_xxxx" async></script>
    </body>
    ```

=== "Next.js (app router)"

    ```tsx
    // app/layout.tsx
    import Script from "next/script";

    export default function RootLayout({ children }: { children: React.ReactNode }) {
      return (
        <html lang="en">
          <body>
            {children}
            <Script
              src="https://chat.example.com/loader.js"
              data-bot="b_xxxx"
              strategy="afterInteractive"
            />
          </body>
        </html>
      );
    }
    ```

=== "Vite or other SPA"

    Add the tag to `index.html`.

=== "Vercel project"

    Nothing special. Vercel serves your static site as usual and the browser loads the loader from your chat domain.

## Make sure your site's own CSP allows it

If your site sends a `Content-Security-Policy`, allow the chat domain:

```
script-src 'self' https://chat.example.com;
frame-src  https://chat.example.com;
```

## Allowed origins must match

The page that shows the bubble must be on one of the bot's **allowed origins**, exactly: scheme, host and port. `https://www.acme.com` does not allow `https://acme.com`. Add both, or use `https://*.acme.com` plus the bare domain.

## Iframe-only fallback

If your platform allows no script tags, embed the iframe directly:

```html
<iframe
  src="https://chat.example.com/embed/b_xxxx"
  title="Chat"
  style="border:0;width:380px;height:560px;max-width:100%"
  loading="lazy"></iframe>
```

You get a fixed chat panel with no floating bubble. It is protected by the same source lock. The widget fills the iframe (`panel` mode).

## How the pieces fit

```mermaid
flowchart LR
    HOST["Your page"] -->|"script tag"| LJS["loader.js"]
    LJS -->|"adds"| IF["iframe /embed/public_id"]
    IF --> WID["Widget in iframe<br/>draws bubble and panel"]
    WID -->|"fetch"| API["/v1/* on chat domain"]
```

The loader and the widget are different programs on different origins. The host page cannot read the iframe's contents, and the widget trusts only messages from the page that is on the allowed list.

The widget tells the loader how big the frame must be and where it goes with one `scb:layout` message (and again whenever that changes, for example when the teaser pops up). The loader clamps every number, so a frame can never cover your whole page, and only goes full screen when the chat is open on a phone-sized viewport. Details: [postMessage between loader and iframe](../api/public.md#postmessage-between-loader-and-iframe).

## Local testing

An `http://localhost` origin can be saved on a bot, but it is only honoured when the server runs with `ENVIRONMENT` other than `production`. In production it is ignored. To test an embed against a staging or preview URL, add that exact preview origin to the bot (for example `https://acme-git-feature.vercel.app`), or create a separate test bot. Remember to remove it afterwards.
