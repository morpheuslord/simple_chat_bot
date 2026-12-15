# Cloudflare setup

The stack uses a token-based **named tunnel**. The `cloudflared` service runs the connector on your host and forwards visitors to `api-public`. Only the hostname you add to the tunnel is reachable from the internet.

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
    Do not point anything at `api-admin`, `dashboard`, `postgres` or `redis`. All services share one compose network, so the connector could reach them: the hostnames you add are the only thing that keeps them private. The dashboard gets its own tunnel, see [Remote console](remote-console.md).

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
    The app bans addresses itself. It does not create Cloudflare firewall rules. If an address is clearly hostile, add a WAF rule by hand.

## Optional: the dashboard from anywhere

The dashboard is private by default (published on `DASHBOARD_BIND` only). To
reach it from outside, don't add it to the chat tunnel. Turn on the
[remote console](remote-console.md) instead: a second tunnel that the stack runs
for you, with its own token (`CONSOLE_TUNNEL_TOKEN` in `.env`, or pasted in the
dashboard), optionally behind Cloudflare Access.

## Checklist

- [ ] Tunnel created, token copied into `TUNNEL_TOKEN`
- [ ] One public hostname `chat.<domain>` to `http://api-public:8080`
- [ ] Turnstile widget hostname equals `CHAT_DOMAIN`
- [ ] Site key and secret copied
- [ ] Optional WAF rules scoped to the chat hostname
