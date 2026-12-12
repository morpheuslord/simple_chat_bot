# Getting started

Follow these pages in order. A first deployment takes about an hour, most of it waiting for Cloudflare and image pulls.

```mermaid
flowchart LR
    A["1. Prerequisites"] --> B["2. Cloudflare<br/>tunnel, Turnstile"]
    B --> C["3. Docker Compose<br/>.env, up -d"]
    C --> D["4. First admin<br/>login, TOTP"]
    D --> E["5. Provider<br/>and prices"]
    E --> F["6. First bot<br/>origins, knowledge"]
    F --> G["7. Embed<br/>loader tag"]
    G --> H["8. Verify"]
```

| Step | Page | You will have |
|---|---|---|
| 1 | [Prerequisites](prerequisites.md) | A domain on Cloudflare, a Docker host, a model provider key |
| 2 | [Cloudflare setup](cloudflare.md) | A tunnel token and Turnstile keys |
| 3 | [Docker Compose](docker-compose.md) | The stack running |
| 4 | [First admin](first-admin.md) | A signed-in dashboard with TOTP |
| 5 | [Providers and prices](first-provider.md) | A tested provider and prices |
| 6 | [First bot](first-bot.md) | A bot with knowledge and a test run |
| 7 | [Embedding on your site](embedding.md) | The bubble on your website |
| 8 | [Verify it works](verify.md) | Proof the lock, challenge and answers work |
| Optional | [Remote console](remote-console.md) | The dashboard on its own domain, behind Cloudflare Access |

!!! tip "If you only want to try it locally"
    Skip Cloudflare and use the [local development stack](../development/local-dev.md). The production stack needs a real hostname and Turnstile keys because the session protocol depends on them.
