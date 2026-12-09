# API reference

Two separate HTTP APIs, served by two separate processes.

```mermaid
flowchart LR
    subgraph Public["Public API (api-public :8080)"]
        L["GET /loader.js"]
        E["GET /embed/id"]
        S["POST /v1/session/*"]
        C["POST /v1/chat"]
        M["GET /v1/media/id"]
    end
    subgraph Admin["Admin API (api-admin :8081)"]
        A["/api/v1/*<br/>auth, bots, knowledge, requests,<br/>bans, providers, settings, ..."]
    end
    V["Visitors via Cloudflare tunnel"] --> Public
    D["Dashboard via nginx /api"] --> Admin
```

| | [Public API](public.md) | [Admin API](../admin-api.md) |
|---|---|---|
| Audience | The widget in visitors' browsers | The dashboard SPA |
| Reachable from | The internet, via the tunnel | The dashboard container only |
| Auth | Embed ticket, Turnstile, session key | Cookie session, TOTP, CSRF |
| OpenAPI docs | Never | Only when `ENVIRONMENT` is not `production` |
| Unknown paths | `404` with no body | `404` JSON error |

Both use JSON and return a request id with errors so you can find the matching row in the [request log](../dashboard/requests.md).
