# Cloudflare setup

The stack uses two Cloudflare Tunnels, each run by its own plain
`cloudflare/cloudflared` container with its own token and its own public
hostname.

| Tunnel | Compose service | Token lives in | Public hostname | Service URL |
|---|---|---|---|---|
| Chat (required) | `cloudflared` | `TUNNEL_TOKEN` in `.env` | `chat.example.com` | `http://api-public:8080` |
| Console (optional) | `console-tunnel` | `CONSOLE_TUNNEL_TOKEN` in `.env` | `console.example.com` | `http://<CONSOLE_BIND>:<CONSOLE_PORT>`, for example `http://192.168.1.40:8095` |

The chat tunnel reaches `api-public` by its compose name. The console tunnel
reaches the dashboard's console listener (container port 8088) where compose
publishes it on the host, `CONSOLE_BIND:CONSOLE_PORT`. Set `CONSOLE_BIND` to
the host's LAN IP, never a public address: that listener treats every request
as coming through Cloudflare.

## 1. Create the chat tunnel

1. Zero Trust dashboard, Networks, Tunnels, Create a tunnel, type Cloudflared.
2. Name it (for example `scb-chat`). Copy the token from the install command
   (the long string after `--token`) into `TUNNEL_TOKEN` in your `.env`.
3. Skip the connector install step: the `cloudflared` service runs it for you.

## 2. Public hostname for the chat tunnel

Add one public hostname to the chat tunnel:

| Field | Value |
|---|---|
| Subdomain / domain | `chat` / `<your domain>` |
| Service type | HTTP |
| URL | `api-public:8080` |

Do not add any other route to this tunnel. In particular, do not point it at
`api-admin`, `dashboard`, `postgres` or `redis`: all of them share the compose
network, so a wrong route would put them on the internet.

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

## 5. Optional: the remote console tunnel

The dashboard is private by default: it is published on `DASHBOARD_BIND`
only. To reach it from anywhere, use the console route instead of opening
that port:

1. Create a second tunnel (for example `scb-console`) and copy its token.
2. Give it one public hostname, for example `console.example.com`, with
   service type HTTP and URL `<CONSOLE_BIND>:<CONSOLE_PORT>`, for example
   `192.168.1.40:8095` (that is, `http://192.168.1.40:8095`).
   Skip the connector install step: the `console-tunnel` service runs
   cloudflared with this token.
3. Create a Cloudflare Access application for that hostname with an allow
   policy for your own identity only.
4. Set `CONSOLE_TUNNEL_TOKEN` in `.env` and run `docker compose up -d`. The
   token is read only from `.env`: the `console-tunnel` container is plain
   cloudflared and cannot use a token pasted in the dashboard. Set the console
   domain and the Access values (`CONSOLE_DOMAIN`, `CF_ACCESS_TEAM_DOMAIN`,
   `CF_ACCESS_AUD`) in `.env` too, or enter them in the dashboard under
   Settings, Access and security; values in `.env` win and show as locked.
5. With both `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN` in `.env`, remote
   access is on by default and api-admin logs a line saying so at startup.
   Otherwise turn it on in the dashboard (Settings, Access and security). A
   choice saved there, on or off, wins over the default, also after restarts.
   The tunnel itself stays connected either way; while remote access is off,
   the admin API refuses every request that comes through it. Use **Test
   connection** on that page to check the console domain answers through the
   tunnel. The "Tunnel connector" line shows "Not checked": the plain
   cloudflared container does not report there, so read
   `docker compose logs console-tunnel` instead.

The full walk-through, including what each status check means, is in
`docs/getting-started/remote-console.md`.

Port 8088 always marks requests as coming through the console: the admin API
then refuses them unless remote access is on and, when Access is set, the
request carries a valid Cloudflare Access token. Port 8080 strips any `CF-*` or
`X-SCB-Route` headers, so a request from your own network can never pretend to
come through the console.
