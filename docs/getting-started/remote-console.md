# Remote console

The dashboard (the console) is private by default: it is published on
`DASHBOARD_BIND`, which is `127.0.0.1` unless you change it. The remote console
lets you reach it from anywhere on its own domain, through its **own**
Cloudflare Tunnel, optionally behind Cloudflare Access. The chat tunnel is not
touched and never learns about the console. Local access keeps working the
whole time.

```
 Your browser ── Cloudflare Access ── console tunnel ──► dashboard:8088 ──► api-admin
 (console.example.com)  (optional)    (console-tunnel service)   (console listener)

 Visitors ────── Cloudflare ───────── chat tunnel ─────► api-public:8080
 (chat.example.com)                   (cloudflared service)
```

- The `console-tunnel` service is part of the compose stack. It stays idle
  until you turn remote access on, then runs `cloudflared` with the token,
  restarts it when you change the settings, and stops it when you turn
  remote access off.
- The token comes from `CONSOLE_TUNNEL_TOKEN` in `.env`, or you paste it in
  the dashboard. A pasted token is stored sealed (encrypted with a key derived
  from `APP_MASTER_KEY`) in the database. Either way it is never shown again.
- The dashboard's port 8088 exists only for this tunnel and is never published
  on the host. Everything that arrives there is treated as a console request:
  the admin API refuses it while remote access is off, and when Access is set
  it also needs a valid Cloudflare Access token. Port 8080, your local
  listener, strips any `CF-*` and `X-SCB-Route` headers, so nothing on your
  network can pretend to be a console request.

You need the **owner** role to change these settings. Other users can view
them.

## Before you start

- The stack runs and you can sign in on your network, for example at
  `http://127.0.0.1:8090`.
- `docker compose ps` lists `console-tunnel` as running. If it is missing, your
  `compose.yaml` is older than 1.0.0: download the release's file and run
  `docker compose up -d`.
- Your domain is on Cloudflare, the same as for the chat tunnel.
- Two-factor sign-in is set up for your account, and you have
  [recovery codes](../dashboard/security.md#recovery-codes).

## 1. Create the console tunnel

1. In the Cloudflare Zero Trust dashboard, open **Networks**, then **Tunnels**,
   and choose **Create a tunnel** of type **Cloudflared**.
2. Name it, for example `scb-console`. This must be a second tunnel, not the
   chat tunnel.
3. On the install step, copy the token: the long text after `--token` in the
   install command. Do not install a connector; the stack runs one for you.

## 2. Give it one public hostname

On the tunnel's next step, add a public hostname. Newer Cloudflare dashboards
call it a published application route.

| Field | Value |
|---|---|
| Subdomain / domain | `console` / `<your domain>` |
| Service type | HTTP |
| URL | `dashboard:8088` |

The service is `http://dashboard:8088` and nothing else. `dashboard` is the
service name on the compose network, so the connector reaches it directly. Do
not route it to `dashboard:8080` (the local listener) or to `api-admin`, and do
not add this hostname to the chat tunnel.

## 3. Protect it with Cloudflare Access (optional, recommended)

Access puts a Cloudflare sign-in in front of the console, so only people you
allow ever see its sign-in page. You can skip this step and add it later.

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

Leave both Access fields empty if you skipped step 3. Fill both or neither.

You can set the console domain and the token in `.env` instead (see the note
below). Remote access is still turned on here.

Press **Save remote access**. Saving turns remote access on, and
`console-tunnel` starts the connector with your token. Give it a minute, then
press **Test connection**.

!!! note "Access values from the environment"
    If `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` are set in `.env`, those win:
    the two fields are locked and say so. Set that way, the Access check also
    applies to the local listener, so every dashboard request needs an Access
    token. Entered in the dashboard instead, Access applies to console requests
    only and your local network keeps working without it.

!!! note "Console domain and token from the environment"
    Instead of typing them here, you can set `CONSOLE_DOMAIN` and
    `CONSOLE_TUNNEL_TOKEN` in `.env`, then run `docker compose up -d`. Values
    set there win: the console domain field and the tunnel token are locked
    and say they are set by `CONSOLE_DOMAIN` or `CONSOLE_TUNNEL_TOKEN`. To
    change them, edit `.env` and run `docker compose up -d` again. You still
    press **Save remote access** to turn remote access on.

## 5. Read the checks

**Test connection** runs four checks. Each one shows **Working**, **Needs a
look**, **Not working** or **Not checked**. While remote access is off, most
of them show **Not checked**.

### Tunnel connector

Whether `console-tunnel` has a live connection to Cloudflare.

| State | What it means | What to do |
|---|---|---|
| Working | Connected, with the number of connections. | Nothing. |
| Needs a look | The connector is starting. | Wait a minute and test again. |
| Not working, "not running" | The `console-tunnel` service is missing from your compose file or stopped. | Use the release's `compose.yaml`, then `docker compose up -d`. |
| Not working, an error | Cloudflare refused the connector, usually a wrong or rotated token. | Copy the token again from the tunnel in Cloudflare and save it (or update `CONSOLE_TUNNEL_TOKEN` in `.env` if it is set there). Check `docker compose logs console-tunnel`. |

### Console domain

The console fetches `https://<console domain>/healthz` through Cloudflare.

| State | What it means | What to do |
|---|---|---|
| Working | The domain answers through the tunnel, behind Access if you set it. | Nothing. |
| Needs a look | You set Access, but the domain answers without an Access sign-in. | Make the Access application cover exactly this hostname. |
| Not working, "could not reach" | No DNS record yet, or no public hostname on the tunnel. | Check step 2. A new record can take a few minutes. |
| Not working, HTTP 502, 503 or 530 | Cloudflare could not reach the console through the tunnel. | Check the connector, and that the service is `http://dashboard:8088`. |
| Not working, another status or a redirect | Something else answers on that hostname. | Remove other routes or redirect rules for the hostname. |

### Cloudflare Access

| State | What it means |
|---|---|
| Working | Every console request needs an Access sign-in from your team domain. It also says whether the values come from the dashboard or the environment. |
| Needs a look | Remote access is on without Access, so anyone who finds the domain reaches the console's sign-in page. Your password and two-factor still protect it. Add Access to keep strangers off the page. |
| Not checked | Remote access is off. |

### Secure cookies

| State | What it means | What to do |
|---|---|---|
| Working | Sign-in cookies on the console domain are `Secure` and host-only. | Nothing. |
| Not working | A console request did not arrive as HTTPS. | Run the dashboard image from the same release as the API, and route the hostname to port 8088, whose listener sets `X-Forwarded-Proto: https`. |
| Not checked | No console domain is set yet. | Save one. |

When the checks are working, open `https://console.example.com`, pass the
Access sign-in if you set it, then sign in to the console as usual.

## Turn it off

Open **Access and security** and press **Turn off remote access**. The
connector stops within a few seconds and console requests are refused at once.
The chat is not affected, and your settings are kept for next time, so turning
it on again needs only **Save remote access**.

To remove it completely, also delete the console tunnel and the Access
application in Cloudflare. The old token stays sealed in the database, but a
deleted tunnel makes it useless.

## Local access stays

The remote console adds a second way in. It never replaces the local one:

- `http://127.0.0.1:8090` (or your `DASHBOARD_BIND` address) works whether
  remote access is on or off, and whether the tunnel is connected or not.
- If you entered the Access values in the dashboard, Access applies to console
  requests only, so the local address needs no Cloudflare sign-in.
- If you lock yourself out of the console domain, for example with a wrong
  Access policy, sign in locally and fix the settings there.

## Good practice

- Turn on **Require two-factor for every user** under
  [Settings](../dashboard/settings.md#two-factor-for-every-user) before you open
  the console to the internet.
- Make recovery codes and keep them offline. See
  [Access and security](../dashboard/security.md#recovery-codes).
- Keep the Access policy to named people. Do not use "Everyone" or a whole
  email domain you do not control.
