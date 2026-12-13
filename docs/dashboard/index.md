# Dashboard guide

The dashboard is a React single-page app served by nginx, talking to the admin API through `/api/`. It is **private by default**: published on `127.0.0.1:8090` only.

```mermaid
flowchart LR
    subgraph Pages
        OV["Overview"]
        BO["Bots"]
        KN["Knowledge"]
        RQ["Requests"]
        BA["Bans"]
        PG["Model playground"]
        TS["Test sets"]
        CO["Cost analysis"]
        PR["Providers and pricing"]
        SE["Settings"]
        US["Users and access"]
        YA["Your account"]
    end
    OV --> RQ
    OV --> KN
    BO --> KN
    KN --> PG
    PG --> TS
    TS --> CO
    RQ --> BA
```

| Page | Use it to |
|---|---|
| [Overview](overview.md) | See traffic, blocks, spend and pending work |
| [Bots](bots.md) | Create and configure bots, copy the embed snippet |
| [Knowledge](knowledge.md) | Add sources, review held items, test retrieval |
| [Requests](requests.md) | Search every message and security event |
| [Bans](bans.md) | Manage bans, exemptions and permanent reviews |
| [Model playground](playground.md) | Run questions through the real pipeline, compare models |
| [Test sets](test-sets.md) | Save questions and re-run them after changes |
| [Cost analysis](cost-analysis.md) | Understand spend, estimate cost, compare models |
| [Providers and pricing](providers.md) | Connect providers and keep the price table right |
| [Settings](settings.md) | Gateway policy, answer mode, defaults, key rotation |
| [Users and access](admins.md) | Add users, set their role and per-area access, reset two-factor |
| [Access and security](security.md) | Turn on the remote console, see signed-in devices, make recovery codes |
| [Your account](admins.md#your-account) | See your own access, change your password |

What you see depends on your role: pages your account cannot open are left out of
the menu, and pages you can only read have no change controls. See
[What each user sees](admins.md#what-each-user-sees).

## Access

| Mode | How |
|---|---|
| Default | `http://127.0.0.1:8090` on the Docker host |
| LAN | Set `DASHBOARD_BIND` to the host's LAN IP. See the [LAN http note](../operations/troubleshooting.md#dashboard-over-lan-http). |
| Remote | The [remote console](../getting-started/remote-console.md): its own Cloudflare tunnel, optionally behind Cloudflare Access. A VPN to your network also works. |

Always on: password login, optional TOTP with recovery codes, HttpOnly SameSite=Strict cookies, CSRF protection, login rate limiting, a 30-minute idle timeout and a 12-hour session limit. See [Admin login](../flows/admin-login.md).

## The audit trail

Every state-changing admin action writes a `security` row to the request log with an event name such as `admin.bots.update`, the admin id, the target and the names of changed fields. It never records secret values. Find them in **Requests** with `kind=security` and event prefix `admin.`.

## Security headers

The dashboard's nginx sends a strict Content-Security-Policy (`default-src 'self'`, no inline scripts), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin` (so the browser still sends an `Origin` header on same-origin writes, which the CSRF check uses), and caches API responses never. It does not send HSTS because it does not terminate TLS. Add HSTS at your HTTPS proxy if you put one in front.
