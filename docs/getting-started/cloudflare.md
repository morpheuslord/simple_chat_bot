# Cloudflare setup

The stack uses a token-based **named tunnel**. `cloudflared` sits alone on the `edge` network with `api-public`, so it can reach the public API and nothing else.

```mermaid
flowchart LR
    V["Visitor"] --> CF["Cloudflare edge<br/>chat.example.com"]
    CF -->|"tunnel"| CD["cloudflared (your host)"]
    CD -->|"http://api-public:8080"| API["api-public"]
    V -.->|"Turnstile widget"| TS["challenges.cloudflare.com"]
    API -.->|"siteverify"| TS
```

## 1. Create the tunnel

1. Zero Trust dashboard, **Networks**, **Tunnels**, **Create a tunnel**, type **Cloudflared**.
2. Name it (for example `scb`). Copy the token from the install command (the long string after `--token`) into `TUNNEL_TOKEN`.
3. **Skip the connector install step.** The compose stack runs `cloudflared` for you.

## 2. Public hostname (chat only)

Add exactly one public hostname to the tunnel:

| Field | Value |
|---|---|
| Subdomain / domain | `chat` / `<your domain>` |
| Service type | HTTP |
| URL | `api-public:8080` |

!!! danger "Do not add any other route"
    Do not point anything at `api-admin`, `dashboard`, `postgres` or `redis`. They are not reachable from the `edge` network anyway, and the dashboard is meant to stay private.

`CHAT_DOMAIN` must equal this hostname, host only and no scheme: `chat.example.com`.

## 3. Turnstile

1. Dashboard, **Turnstile**, **Add widget**.
2. **Hostname:** your chat domain (`chat.example.com`).
3. **Mode:** Managed (or Invisible if you prefer).
4. Copy the **site key** to `TURNSTILE_SITE_KEY` and the **secret** to `TURNSTILE_SECRET_KEY`.

The server checks that Cloudflare reports the hostname you set here, so the widget hostname and `CHAT_DOMAIN` must match exactly.

## 4. Optional WAF rules

**Security**, **WAF**, **Custom rules**, scoped to the chat hostname. The app has its own scoring and bans, so these are an extra layer, not a replacement.

=== "Block datacenter ASNs on the API"

    ```
    (http.host eq "chat.example.com" and http.request.uri.path matches "^/v1/" and ip.src.asnum in {14061 16509 14618 16276 24940 63949})
    ```

    Action: **Block**, or **Managed Challenge** to be gentler. The ASNs shown are DigitalOcean, AWS, Hetzner, OVH and Linode. Adjust to taste. The rule is scoped to `/v1/`, so the embed page stays open.

=== "Country allowlist on the API"

    ```
    (http.host eq "chat.example.com" and http.request.uri.path matches "^/v1/" and not ip.src.country in {"US" "CA" "GB" "DE"})
    ```

=== "Rate limiting"

    Use Cloudflare rate limiting rules on `/v1/chat` and `/v1/session/*` as a first line. The app enforces its own limits (20 messages and 5 challenges per 10 minutes per address by default), so keep Cloudflare's slightly looser.

!!! warning "Bans are not pushed to Cloudflare"
    The app bans addresses itself. It does not create Cloudflare firewall rules automatically in 0.1.0. If an address is clearly hostile, add a WAF rule by hand.

## Optional: dashboard behind Cloudflare Access

The dashboard is private by default (published on `DASHBOARD_BIND` only). To reach it from outside:

1. Run a second route to the dashboard. The stack keeps `cloudflared` off the dashboard network on purpose, so run a **separate connector** on a different host or network, or put the dashboard behind a VPN instead.
2. Create an **Access application** for that hostname with an allow policy for your identity only.
3. Set `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` (the application's AUD tag) so the admin API also checks the `Cf-Access-Jwt-Assertion` header.
4. Local admin login and TOTP still apply on top.

```mermaid
flowchart LR
    A["You"] --> ACC["Cloudflare Access<br/>identity check"]
    ACC --> T2["Second tunnel connector"]
    T2 --> DSH["dashboard"]
    DSH --> ADM["api-admin<br/>checks Cf-Access-Jwt-Assertion"]
    ADM --> LOGIN["Password + TOTP"]
```

## Checklist

- [ ] Tunnel created, token copied into `TUNNEL_TOKEN`
- [ ] One public hostname `chat.<domain>` to `http://api-public:8080`
- [ ] Turnstile widget hostname equals `CHAT_DOMAIN`
- [ ] Site key and secret copied
- [ ] Optional WAF rules scoped to the chat hostname
