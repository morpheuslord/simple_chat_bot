# Troubleshooting

Find your symptom, check the likely causes in order, apply the fix.

```mermaid
flowchart TD
    S["Symptom"] --> A{"Visitors or dashboard?"}
    A -->|"visitors"| V["Check tunnel, then embed, then challenge, then chat"]
    A -->|"dashboard"| D["Check port bind, cookies, login"]
    A -->|"background work"| W["Check worker logs"]
```

## Quick triage

```bash
docker compose -p <project> ps        # plain compose: scb; a compose manager: its stack name
docker compose -p <project> logs --tail 100 api-admin api-public worker
```

## The bubble does not appear

| Likely cause | How to check | Fix |
|---|---|---|
| Script tag wrong or blocked | Browser console: 404 or CSP error for `loader.js` | Check the `src` host equals `CHAT_DOMAIN`. Allow the chat domain in your site's CSP `script-src` and `frame-src`. |
| Tunnel down | `https://CHAT_DOMAIN/loader.js` returns 502 or Cloudflare error | Check `cloudflared` logs and `TUNNEL_TOKEN`. |
| Hostname route wrong | Tunnel public hostname is not `http://api-public:8080` | Fix it in the Zero Trust dashboard. |
| `data-bot` wrong | Embed page shows "chat unavailable" | Copy the snippet again from the bot page. |
| Bot disabled | Same unavailable page | Enable the bot. |
| Host origin not allowed | Frame refused in console: "Refused to frame" | Add the exact origin (`https://www.acme.com` is not `https://acme.com`). |
| Ad blocker or privacy extension | Works in a private window | Some blockers hide chat widgets. Ask the visitor to allow the site, or choose a plain subdomain name. |

## The bubble appears but the chat says unavailable

| Likely cause | Fix |
|---|---|
| Embed opened outside an iframe | Expected. Use the loader or an iframe. |
| Referer stripped by your site's `Referrer-Policy: no-referrer` | Use `strict-origin-when-cross-origin` (browser default) on the host site. |
| Address is banned | Check **Bans**. Lift or exempt the address. |
| Origin has a trailing path or wrong scheme | Origins are `scheme://host[:port]` only. |

## A visitor says chat is paused

The widget tells a banned visitor that chat is paused for their connection, when to try again, and a reference such as `B-1A2B3C4D`.

| Likely cause | Fix |
|---|---|
| A temporary ban from hard or repeated medium signals | Find the reference on **Bans** and open **Why** to see the signals. If the ban was wrong, use **Lift — it was a mistake**, so it does not count towards longer bans. |
| A manual ban covering their address range | Lift it, or narrow it. |
| Too many genuine visitors banned after a policy change | Set enforcement to "Monitor only" on **Settings** while you tune the numbers. Would-be bans go to the `api-public` log. |

## "Always reverify" or Turnstile loops

| Likely cause | Fix |
|---|---|
| Turnstile widget hostname differs from `CHAT_DOMAIN` | Make them identical in Cloudflare and the environment. |
| Wrong Turnstile secret or site key | Re-copy both. Redeploy. |
| Clock skew on the host | Fix NTP. Challenges and tokens are time-bound. |
| Visitor changes network or user agent mid-session | Expected. They re-verify. |
| Browser blocks `sessionStorage` in the iframe | Some strict settings. The widget falls back to verifying again per page. |
| Not forwarding the real IP | `CF-Connecting-IP` missing, so the API answers `400 bad_request` and the embed page says unavailable. Visitors must reach `api-public` through the tunnel, not on `PUBLIC_API_PORT`. |
| Message budget used | Normal after 10 messages by default. Raise `messages_per_session` if too tight. |
| Score at 20 or more | Forced re-verify. See the address in **Bans**. |

## Dashboard over LAN http

Symptom: you set `DASHBOARD_BIND` to a LAN address and open `http://192.168.x.x:8090`. The dashboard shows an "insecure connection" banner.

Cause: on plain `http://` to anything but localhost, the admin API drops the `__Host-` prefix and the `Secure` flag from the session cookies, because browsers would refuse to store them. Sign-in works, but the cookies travel in clear text on your network. The server logs `admin served over plain http; cookies are not Secure` once.

Fixes, best first:

1. Reach it through `http://127.0.0.1:8090` using an SSH tunnel: `ssh -L 8090:127.0.0.1:8090 user@host`.
2. Put an HTTPS reverse proxy (Caddy, Traefik, nginx) in front, with a certificate, and browse to `https://`. The proxy must send `X-Forwarded-Proto: https`, so the cookies become `Secure` with the `__Host-` prefix again.
3. Turn on the [remote console](../getting-started/remote-console.md): its own Cloudflare tunnel serves the dashboard over HTTPS, optionally behind Cloudflare Access.

If login keeps sending you back to the sign-in page, a proxy in front is probably stripping cookies or the `X-CSRF-Token` header.

## Dashboard login: other problems

| Symptom | Cause and fix |
|---|---|
| `invalid_credentials` for the right password | Wrong email, disabled account, or rate limit. Wait 15 minutes. |
| `invalid_code` | Phone clock off. Sync it. Each code works once. |
| `csrf_failed` | Cookies blocked, or a proxy strips headers. Check `X-CSRF-Token` reaches the API. |
| `access_denied` | Cloudflare Access is configured but the `Cf-Access-Jwt-Assertion` header is missing or invalid. Reach it through Access. If `CF_ACCESS_TEAM_DOMAIN` and `CF_ACCESS_AUD` are set in `.env`, this also applies on your local network. |
| Signed out after a short break | Sessions end after 30 minutes without a request, and 12 hours after sign-in. See [Session timeouts](../dashboard/security.md#session-timeouts). |
| Lost authenticator, recovery codes at hand | Choose **Use a recovery code instead** at the two-factor step. |
| Lost authenticator | Another admin resets TOTP, or clear it in the database ([First admin](../getting-started/first-admin.md#lost-your-authenticator)). |

## Remote console

| Symptom | Fix |
|---|---|
| **Tunnel connector** is not working | See the checks table in [Remote console](../getting-started/remote-console.md#5-read-the-checks). Read `docker compose logs console-tunnel`. |
| Console domain shows a Cloudflare 502 or 530 page | The public hostname's service must be `http://dashboard:8088`, on the console tunnel, not the chat tunnel. |
| Signed in on the console domain, then sent back to sign-in | The request did not arrive as HTTPS. Route the hostname to port 8088, not 8080. |
| Locked out by an Access policy | Sign in locally at `http://127.0.0.1:8090` and fix or clear the Access fields under **Access and security**. |

## Answers are wrong or missing

| Symptom | Likely cause | Fix |
|---|---|---|
| "I don't have that information" for something documented | Retrieval miss, or the item is `held` | Use **Test a question**. Approve held items. Add an FAQ with the visitor's wording. |
| Answers dropped sentences or became not-in-knowledge | Grounding check flagged unsupported facts | Put the numbers and names in the text. See [Writing good knowledge](../knowledge/writing-knowledge.md). |
| Everything is `not_in_knowledge` | Knowledge not `ready`, or all held | Check source status and the review queue. |
| Non-English answers always slow | Always judged (the embedding model is English) | Expected. |
| Bot refuses valid questions as off topic | Persona and purpose too narrow | Broaden purpose and topics. Re-run your test set. |
| `unavailable` replies | Provider failure, wrong key or model name, a model that always thinks, a provider that is disabled, or the spend cap reached. These are `200` replies with label `unavailable`, not HTTP errors | Use **Test** on the provider. Check the spend cap. In the playground the run's notes say which it was. |

## Ingestion

| Symptom | Fix |
|---|---|
| Source stuck in `queued` | Worker down or Redis queue lost. Check worker logs. Press **Re-ingest**. |
| `failed` with a reason | Read the reason. Corrupt, password-protected or oversized files fail by design. |
| Worker killed (OOM) | Give the host more memory or free some, lower `WORKER_THREADS` (and keep `WORKER_CONCURRENCY` at 1), upload fewer or smaller files. A job lost this way is retried after 5 minutes, and fails after 3 attempts. |
| `failed`: "Converting this file took longer than the … limit" | OCR and table detection ran past `WORKER_DOCUMENT_TIMEOUT_S` (20 minutes). The worker log has one `Docling pass` line per pass with its time. Split the document, give the worker more CPUs (and raise `WORKER_THREADS`), or raise the limit (at most 75% of `WORKER_JOB_TIMEOUT_S`). |
| `failed`: "Ingestion took too long" | The job ran past `WORKER_JOB_TIMEOUT_S` (30 minutes). Split the document, or raise the timeout on the worker. |
| `failed`: "kept failing and was stopped" | Three attempts crashed. The file may be too large or damaged. Check the worker log. |
| Compose shows `worker` unhealthy | The Redis heartbeat is missing. Check the worker logs and that Redis is reachable. |
| OCR very slow | Expected on small ARM CPUs. Ingest scanned documents from a faster machine, or be patient. |
| Crawl found nothing | `robots.txt` disallows, or the start URL resolves to a private address. |
| Upload rejected `415` | Extension and file signature disagree, or the type is unsupported. Convert legacy Office files. |

## Stack will not start

| Symptom | Fix |
|---|---|
| Compose error `set X` | A required variable is empty. Fill it. |
| `api-admin` restarts or never turns healthy, `api-public`/`worker`/`dashboard` stay in `created` | `api-admin` runs the migrations before it serves. Read `docker compose logs api-admin`. Usually a wrong `POSTGRES_PASSWORD` against an existing database, or a failed migration. |
| `api-admin` log: `... is not writable by app (10001:10001)` | The media folder could not be handed to the app user (for example an NFS share that squashes root). On the host run `chown -R 10001:10001 "$SCB_DATA_DIR/media"` and redeploy. |
| `api-admin` log: `cannot switch to user 'app'` | `api-admin` must start as root to hand `media/` to the app user. Keep `user: "0:0"` on `api-admin`, and don't add `cap_drop` to it in an override file. |
| `Permission denied` on `postgres/`, `redis/` or `media/` on an SELinux host | Keep the `:z` suffix on the bind mounts in `compose.yaml`; it relabels the folders for container use. |
| Stack starts with no bots after upgrading from 0.1.0 | The data is still in the old named volumes. Follow [Upgrading from 0.1.0 to 0.1.1](upgrades.md#upgrading-from-010-to-011-move-named-volumes-to-bind-mounts). |
| A compose manager shows `UNHEALTHY  EXITED(1)` | An old container is left from a service the new file no longer has, such as the one-shot `migrate` from 0.1.0. Run `docker compose -p <project> up -d --remove-orphans`. |
| Compose error `set SCB_DATA_DIR in .env` | 1.0.0 has no default data folder. Set `SCB_DATA_DIR` in `.env`; when upgrading, point it at your existing data. See [Upgrades](upgrades.md#upgrading-from-01x-to-100). |
| Chat shows "The assistant is unavailable right now" now and then | The widget got no usable answer. In the browser's Network tab, a **502** means the tunnel could not reach `api-public` (check `docker compose logs api-public` and `cloudflared` for restarts); before 0.1.3 this also happened on idle connections. A status of 0 or "CORS error" with `cf-mitigated: challenge` means a Cloudflare security rule challenged the API call: skip Bot Fight Mode and managed challenges for the chat hostname, since Turnstile already guards it. A **503** comes from the app itself, and its log says why. |
| `api-public` unhealthy | Check `DATABASE_URL` credentials and that `api-admin` is healthy (it runs the migrations). |
| Chat works locally, not publicly | Tunnel hostname must point to `http://api-public:8080` and `CHAT_DOMAIN` must match. |
| Everything 404 on the chat hostname | The tunnel reaches the app, and the app 404s unknown paths by design. Use `/loader.js` to test. |
| Images fail to pull | Check `SCB_VERSION` exists on GHCR, and that the host can reach `ghcr.io`. |

## Costs higher than expected

See [Cost analysis](../dashboard/cost-analysis.md): look at refusal share, abuse share, judge share and unpriced models.

## Still stuck

Search the [Requests](../dashboard/requests.md) page for the `request_id` in the error, read the service logs around that time, and check the [flow](../flows/index.md) for the step that failed.
