# Key rotation

Different secrets rotate differently.

```mermaid
flowchart TD
    K["Which secret?"] --> A["Provider API key"]
    K --> B["Turnstile keys"]
    K --> C["Session, embed and media signing keys"]
    K --> D["APP_MASTER_KEY"]
    K --> E["Postgres password"]
    K --> F["Tunnel token"]
    A --> A1["Edit the provider in the dashboard"]
    B --> B1["Change env var, redeploy"]
    C --> C1["Automatic daily, or Rotate now"]
    D --> D1["No re-seal tool: treat as a reset"]
    E --> E1["ALTER USER, change env var, redeploy"]
    F --> F1["Roll the token in Cloudflare, change env var, redeploy"]
```

| Secret | Where it lives | How to rotate |
|---|---|---|
| Provider API keys | Postgres (sealed) | Dashboard, **Providers**, edit, enter the new credentials. They replace the stored set. |
| Turnstile site and secret keys | Environment | Create or roll the widget in Cloudflare, update `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`, redeploy. |
| Session, embed and media signing keys | Postgres (sealed) | Rotated automatically every 24 hours. **Rotate now** in Settings forces it. |
| `APP_MASTER_KEY` | Environment | See below. |
| Postgres password | Environment and database | `ALTER USER scb PASSWORD '...'`, update `POSTGRES_PASSWORD`, redeploy. |
| Tunnel token | Environment | Roll in Cloudflare, update `TUNNEL_TOKEN`, redeploy. |
| Admin passwords | Postgres (argon2) | Dashboard, **Admins**. Ends that admin's other sessions. |

## Signing key rotation in detail

```mermaid
stateDiagram-v2
    [*] --> Current: created
    Current --> Retired: next rotation (24 h)
    Retired --> Gone: 24 h + 1 h after retirement
    Gone --> [*]
```

Tokens carry a `kid`. New tokens use the current key. Old tokens still verify with their key until it is gone. Rotation happens lazily under a Postgres advisory lock: the first API process that needs a signing key and finds the current one older than 24 hours creates a new one, so two processes never rotate at once. Keys are cached in memory for a minute. No worker job is involved. Rotating never logs anyone out mid-session, except those whose key has been gone for over an hour.

If you suspect a signing key leaked, press **Rotate now**, and consider that tokens signed with the old key still verify for up to 25 hours. Sessions are bound to IP and user agent hashes and expire in 30 minutes anyway.

## `APP_MASTER_KEY`

!!! danger "Do not just change it"
    Changing the master key makes every sealed value unreadable: provider credentials, TOTP secrets, signing keys. The platform has no built-in re-seal command in 0.1.0, so a master key change is a reset (see below). If you must rotate for hygiene, keep the old key and a fresh backup, then expect to re-enter provider credentials and reset TOTP for every admin.

If you lose it and have no copy, treat it as a reset: set a new key, re-enter provider credentials, reset TOTP for every admin (via database, see [First admin](../getting-started/first-admin.md#lost-your-authenticator)), and let signing keys regenerate. Delete the old `signing_keys` rows first.

## After rotating

- Provider key: use **Test** on the provider.
- Turnstile: open the embed on your site and send a message.
- Database password: check `api-public` is healthy.
