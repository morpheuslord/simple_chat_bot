# Remote console

The dashboard (the console) is private by default: it is published on
`DASHBOARD_BIND`, which is `127.0.0.1` unless you change it. The remote console
lets you reach it from anywhere on its own domain, through its **own**
Cloudflare Tunnel, optionally behind Cloudflare Access. The chat tunnel is not
touched and never learns about the console. Local access keeps working the
whole time.

```
 Your browser ── Cloudflare Access ── console tunnel ──► LAN-IP:8095 ──► dashboard:8088 ──► api-admin
 (console.example.com)  (optional)    (console-tunnel service)               (console listener)

 Visitors ────── Cloudflare ───────── chat tunnel ─────► api-public:8080
 (chat.example.com)                   (cloudflared service)
```

- The `console-tunnel` service is a plain `cloudflare/cloudflared` container
  in the compose stack, like the chat tunnel. It stays connected all the time;
  whether remote access is on decides whether the console answers.
- With both `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN` set in `.env`, remote
  access is **on by default**. Once an owner turns it off (or on) in the
  dashboard, that choice is saved and wins over the default, also after a
  restart.
- The token comes from `CONSOLE_TUNNEL_TOKEN` in `.env` only. Compose refuses
  to start without it; delete the `console-tunnel` service if you don't use
  the remote console.
- The dashboard's port 8088 exists only for this tunnel. Compose publishes it
  on `CONSOLE_BIND:CONSOLE_PORT` (default `127.0.0.1:8095`); set `CONSOLE_BIND`
  to the host's LAN IP, never a public address. Everything that arrives there
  is treated as a console request:
  the admin API refuses it while remote access is off, and when Access is set
  it also needs a valid Cloudflare Access token. Port 8080, your local
  listener, strips any `CF-*` and `X-SCB-Route` headers, so nothing on your
  network can pretend to be a console request.

You need the **owner** role to change these settings. Other users can view
them.

## Before you start

- The stack runs and you can sign in on your network, for example at
  `http://127.0.0.1:8090`.
- `CONSOLE_TUNNEL_TOKEN`, `CONSOLE_BIND` (the host's LAN IP) and, if you
  like, `CONSOLE_DOMAIN` are set in `.env`, and `docker compose ps` lists
  `console-tunnel` as running.
- Your domain is on Cloudflare, the same as for the chat tunnel.
- Two-factor sign-in is set up for your account, and you have
  [recovery codes](../dashboard/security.md#recovery-codes).

## 1. Create the console tunnel

1. In the Cloudflare Zero Trust dashboard, open **Networks**, then **Tunnels**,
   and choose **Create a tunnel** of type **Cloudflared**.
2. Name it, for example `scb-console`. This must be a second tunnel, not the
   chat tunnel.
3. On the install step, copy the token: the long text after `--token` in the
   install command, and put it in `CONSOLE_TUNNEL_TOKEN` in `.env`. Do not
   install a connector; the stack's `console-tunnel` service is the connector.

## 2. Give it one public hostname

On the tunnel's next step, add a public hostname. Newer Cloudflare dashboards
call it a published application route.

| Field | Value |
|---|---|
| Subdomain / domain | `console` / `<your domain>` |
| Service type | HTTP |
| URL | `192.168.1.40:8095` (your `CONSOLE_BIND`:`CONSOLE_PORT`) |

The service is the console listener on the host, for example
`http://192.168.1.40:8095`, and nothing else. Using the host's LAN address
means the connector does not depend on Docker's service-name lookup. Do not
route it to the local listener (`DASHBOARD_PORT`) or to `api-admin`, and do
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

## 4. Turn it on

### With `CONSOLE_DOMAIN` in `.env` (on by default)

If `.env` sets both `CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN`, there is
nothing to switch on: after `docker compose up -d`, console requests are
accepted. `docker logs` for `api-admin` shows one line at startup that says
so:

```
remote access is on for console.example.com: CONSOLE_DOMAIN and CONSOLE_TUNNEL_TOKEN are set and it has not been turned off in the dashboard
```

**Access and security** shows remote access as **On**, with a note that it
comes from the environment. To add Cloudflare Access values there, fill them
in and press **Save remote access**; that also saves "on" as your choice.

This default only applies while nobody has made a choice. If remote access was
turned off in the dashboard before, it stays off; press **Save remote access**
to turn it on again.

### Without `CONSOLE_DOMAIN` in `.env`

Sign in on your local network (for example `http://127.0.0.1:8090`) and open
**Access and security**. Under **Reach the console through Cloudflare**:

| Field | Value |
|---|---|
| Console domain | `console.example.com` (hostname only, no `https://`) |
| Access team domain | `yourteam.cloudflareaccess.com` |
| Access audience tag | the AUD tag from step 3 |

Leave both Access fields empty if you skipped step 3. Fill both or neither.

The tunnel token is not entered here: it comes from `CONSOLE_TUNNEL_TOKEN` in
`.env` and the field shows as locked. You can set the console domain in `.env`
too (see the note below), and then remote access is on by default.

Press **Save remote access**. Saving turns remote access on, and console
requests are accepted from then on. Press **Test connection**.

!!! note "Access values from the environment"
    If `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` are set in `.env`, those win:
    the two fields are locked and say so. Set that way, the Access check also
    applies to the local listener, so every dashboard request needs an Access
    token. Entered in the dashboard instead, Access applies to console requests
    only and your local network keeps working without it.

!!! note "Console domain from the environment"
    Instead of typing it here, you can set `CONSOLE_DOMAIN` in `.env`, then run
    `docker compose up -d`. A value set there wins: the console domain field is
    locked and says it is set by `CONSOLE_DOMAIN`. To change it, edit `.env`
    and run `docker compose up -d` again. With `CONSOLE_TUNNEL_TOKEN` set as
    well, remote access is then on without pressing **Save remote access**,
    unless it was turned off in the dashboard before.

## 5. Read the checks

**Test connection** runs four checks. Each one shows **Working**, **Needs a
look**, **Not working** or **Not checked**. While remote access is off, most
of them show **Not checked**.

### Tunnel connector

The `console-tunnel` container is plain `cloudflared` and does not report to
the console, so this check shows **Not checked** with a pointer to its logs.
Use the **Console domain** check below, which tests the whole path, and
`docker compose logs console-tunnel` (look for `Registered tunnel connection`)
for the connector itself.

### Console domain

The console fetches `https://<console domain>/healthz` through Cloudflare.

| State | What it means | What to do |
|---|---|---|
| Working | The domain answers through the tunnel, behind Access if you set it. | Nothing. |
| Needs a look | You set Access, but the domain answers without an Access sign-in. | Make the Access application cover exactly this hostname. |
| Not working, "could not reach" | No DNS record yet, or no public hostname on the tunnel. | Check step 2. A new record can take a few minutes. |
| Not working, HTTP 502, 503 or 530 | Cloudflare could not reach the console through the tunnel. | Check `docker compose logs console-tunnel`, that the service is `http://<CONSOLE_BIND>:<CONSOLE_PORT>`, and that the host's firewall lets the connector reach that port. If more than one connector runs with this token, every one of them must reach that address. |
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
| Not working | A console request did not arrive as HTTPS. | Run the dashboard image from the same release as the API, and route the hostname to `CONSOLE_PORT` (container port 8088), whose listener sets `X-Forwarded-Proto: https`. |
| Not checked | No console domain is set yet. | Save one. |

When the checks are working, open `https://console.example.com`, pass the
Access sign-in if you set it, then sign in to the console as usual.

## Turn it off

Open **Access and security** and press **Turn off remote access**. Console
requests are refused at once. The connector stays connected; stop it with
`docker compose stop console-tunnel` if you want it gone too.
The chat is not affected, and your settings are kept for next time, so turning
it on again needs only **Save remote access**.

Turning it off is saved, so it also wins over the default from
`CONSOLE_DOMAIN` and `CONSOLE_TUNNEL_TOKEN`: remote access stays off after
`docker compose up -d` or a restart, and the dashboard says it was turned off
there. Leaving `.env` as it is does not turn it back on.

To remove it completely, also delete the console tunnel and the Access
application in Cloudflare, remove the `console-tunnel` service from
`compose.yaml` and `CONSOLE_TUNNEL_TOKEN` from `.env`.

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
