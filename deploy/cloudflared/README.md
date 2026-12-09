# Cloudflare setup

The stack uses a token-based named tunnel. `cloudflared` sits alone on the
`edge` network with `api-public`, so it can reach the public API and nothing else.

## 1. Create the tunnel

1. Zero Trust dashboard, Networks, Tunnels, Create a tunnel, type Cloudflared.
2. Name it (for example `scb`). Copy the token from the install command
   (the long string after `--token`) into `TUNNEL_TOKEN` in your env.
3. Skip the connector install step: the compose stack runs it for you.

## 2. Public hostname (chat only)

Add one public hostname to the tunnel:

| Field | Value |
|---|---|
| Subdomain / domain | `chat` / `<your domain>` |
| Service type | HTTP |
| URL | `api-public:8080` |

Do not add any other route. In particular, do not point anything at
`api-admin`, `dashboard`, `postgres` or `redis`. Those are not reachable from
the `edge` network anyway.

`CHAT_DOMAIN` must equal this hostname (`chat.example.com`).

## 3. Turnstile

1. Dashboard, Turnstile, Add widget.
2. Hostname: your chat domain (`chat.example.com`).
3. Mode: Managed (or Invisible if you prefer).
4. Copy the site key to `TURNSTILE_SITE_KEY` and the secret to `TURNSTILE_SECRET_KEY`.

## 4. Optional WAF rules

Security, WAF, Custom rules, scoped to the chat hostname. Examples:

Block known datacenter networks from the chat API (keep the embed page open if
needed by narrowing the path):

```
(http.host eq "chat.example.com" and http.request.uri.path matches "^/v1/" and ip.src.asnum in {14061 16509 14618 16276 24940 63949})
```

Action: Block (or Managed Challenge to be gentler). Adjust the ASN list to taste;
the ones above are DigitalOcean, AWS, Hetzner, OVH and Linode.

Country rule, allow only some countries on the API:

```
(http.host eq "chat.example.com" and http.request.uri.path matches "^/v1/" and not ip.src.country in {"US" "CA" "GB" "DE"})
```

Cloudflare's own bot score and rate limiting rules also work well here. The
app does its own per-IP scoring and bans, so these are an
extra layer, not a replacement.

## 5. Optional: dashboard behind Cloudflare Access

The dashboard is private by default (published on `DASHBOARD_BIND` only). To
reach it from outside:

1. Run a second route to the dashboard. The stack keeps `cloudflared` off the
   dashboard network on purpose, so run a separate connector for this on a
   different host or network, or put the dashboard behind a VPN instead.
2. Create an Access application for that hostname with an allow policy for
   your identity only.
3. Set `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` (the application's AUD tag)
   so the admin API also checks the `Cf-Access-Jwt-Assertion` header.
4. Local admin login and TOTP still apply on top.
