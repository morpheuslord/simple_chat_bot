# Remote console

The dashboard (the console) is private by default: it is published on
`DASHBOARD_BIND`, which is `127.0.0.1` unless you change it. The remote console
lets you reach it from anywhere on its own domain, through its **own**
Cloudflare Tunnel, behind Cloudflare Access. The chat tunnel is not touched and
never learns about the console.

```
 Your browser ── Cloudflare Access ── console tunnel ──► dashboard:8088 ──► api-admin
 (console.example.com)                (console-tunnel service)   (console listener)

 Visitors ────── Cloudflare ───────── chat tunnel ─────► api-public:8080
 (chat.example.com)                   (chat-tunnel service)
```

- The `console-tunnel` service is part of the compose stack. It stays idle
  until you turn remote access on, then runs `cloudflared` with the token you
  saved, restarts it when you change the settings, and stops it when you turn
  remote access off.
- The token is stored sealed (encrypted with a key derived from
  `APP_MASTER_KEY`) in the database and is never shown again.
- The dashboard's port 8088 exists only for this tunnel and is never published
  on the host. Everything that arrives there is treated as a console request:
  the admin API refuses it while remote access is off, and when Access is set
  it also needs a valid Cloudflare Access token. Port 8080, your local
  listener, strips any `CF-*` and `X-SCB-Route` headers, so nothing on your
  network can pretend to be a console request.

You need the **owner** role to change these settings. Other users can view
them.

## 1. Create the console tunnel

1. In the Cloudflare Zero Trust dashboard, open **Networks, Tunnels** and
   choose **Create a tunnel**, type **Cloudflared**.
2. Name it, for example `scb-console`. This must be a second tunnel, not the
   chat tunnel.
3. On the install step, copy the token: the long text after `--token` in the
   install command. Do not install a connector; the stack runs one for you.

## 2. Give it one public hostname

| Field | Value |
|---|---|
| Subdomain / domain | `console` / `<your domain>` |
| Service type | HTTP |
| URL | `dashboard:8088` |

Point it at `dashboard:8088` and nothing else. Do not route it to
`dashboard:8080` (the local listener) or to `api-admin` directly.

## 3. Protect it with Cloudflare Access

1. In Zero Trust, open **Access, Applications**, **Add an application**, type
   **Self-hosted**.
2. Application domain: the console hostname, for example `console.example.com`.
3. Add a policy that allows only you (for example your email address, with a
   one-time PIN or your identity provider). Keep the session short.
4. Save, then open the application's **Overview** and copy the **Application
   Audience (AUD) tag**.
5. Note your **team domain**, for example `yourteam.cloudflareaccess.com`
   (Settings, Custom pages, or the address of your Access login page).

The console's own sign-in and two-factor still apply on top of Access.

## 4. Turn it on in the dashboard

Sign in on your local network (for example `http://127.0.0.1:8090`) and open
**Access and security**. Under **Reach the console through Cloudflare**:

| Field | Value |
|---|---|
| Console domain | `console.example.com` (hostname only, no `https://`) |
| Tunnel token | the token from step 1 |
| Access team domain | `yourteam.cloudflareaccess.com` |
| Access audience tag | the AUD tag from step 3 |

Press **Save remote access**. Saving turns remote access on. Give the connector
a minute, then press **Test connection**.

!!! note "Access values from the environment"
    If `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` are set in `.env`, those win:
    the two fields are locked and say so. Set that way, the Access check also
    applies to the local listener, so every dashboard request needs an Access
    token. Entered in the dashboard instead, Access applies to console requests
    only and your local network keeps working without it.

## 5. Read the checks

**Test connection** runs four checks. Each one is **Working**, **Needs a
look**, **Not working** or **Not checked**.

| Check | Working means | If it is not working |
|---|---|---|
| Tunnel connector | `console-tunnel` is connected to Cloudflare (it shows how many connections). | "Not running in this install": the `console-tunnel` service is missing from your compose file or stopped; add it from the release's `compose.yaml` and run `docker compose up -d`. "Cannot connect": the token is wrong or was rotated in Cloudflare; paste it again. "Starting": wait a minute and test again. |
| Console domain | `https://<console domain>` answers through the tunnel, behind Access. | "Could not reach": the public hostname is missing or the DNS record is not there yet. HTTP 502, 503 or 530 from Cloudflare: the hostname's service is not `http://dashboard:8088`, or the connector is down. "Needs a look" with "answers without a Cloudflare Access sign-in": your Access application does not cover this hostname. |
| Cloudflare Access | Every console request needs an Access sign-in from your team domain. | "Needs a look": Access is not set up, so anyone who finds the domain reaches the sign-in page. Add the application and enter both values. |
| Secure cookies | Sign-in cookies on the console domain are `Secure` and host-only. | "Not working": the request did not arrive as HTTPS. The dashboard image's console listener sets `X-Forwarded-Proto: https`; check that you run the matching dashboard image and route to port 8088. |

When all four are working, open `https://console.example.com`, pass the Access
sign-in, then sign in to the console as usual.

## Turn it off

Open **Access and security** and press **Turn off remote access**. The
connector stops within a few seconds and console requests are refused at once.
The console keeps working on its published port on your network, the chat is
not affected, and your settings are kept for next time.

To remove it completely, also delete the console tunnel and the Access
application in Cloudflare, and clear the stored token (empty the Tunnel token
field and save).

## Good practice

- Turn on **Require two-factor for every user** under
  [Settings](../dashboard/settings.md#two-factor-for-every-user) before you open
  the console to the internet.
- Make recovery codes and keep them offline. See
  [Access and security](../dashboard/security.md#recovery-codes).
- Keep the Access policy to named people. Do not use "Everyone" or a whole
  email domain you do not control.
