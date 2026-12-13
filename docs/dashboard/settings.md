# Settings

Install-wide settings. Changes apply immediately.

| Section | Fields | Reference |
|---|---|---|
| Gateway policy | Score half-life, warn, throttle and ban thresholds, throttle seconds, ban ladder, permanent-flag rule, and the graded-ban fields: enforcement (enforce or monitor only), soft signal cap, hard points and medium signals needed to ban, evidence window, good replies before trust, trusted point factor | [Gateway policy](../configuration/gateway-policy.md) |
| Answer mode | `single_pass` | [Answer mode](../configuration/answer-mode.md) |
| Test spend cap | Daily USD cap for the playground and test sets | [Rate limits](../configuration/rate-limits.md) |
| Default limits | Limits applied to newly created bots | [Bot settings](../configuration/bot-settings.md#limits) |
| Environment (read only) | Chat domain, retention days, Turnstile site key, whether secrets are set, whether Cloudflare Access is on | [Environment variables](../configuration/environment.md) |
| Dashboard sign-in | **Require two-factor for every user** | [Two-factor sign-in](#two-factor-for-every-user) |
| Signing keys | **Rotate now** | [Key rotation](../operations/key-rotation.md) |

## Read-only environment panel

The dashboard shows what the running containers were started with, so you can confirm configuration without opening `.env` on the host. Secrets appear only as **set** or **not set**.

```mermaid
flowchart LR
    ENV["Environment"] --> API["api-admin"]
    API --> UI["Settings page<br/>chat_domain, retention_days,<br/>turnstile_site_key,<br/>turnstile_secret_set, master_key_set,<br/>cloudflare_access_enabled"]
```

## Updating

Each section you save is replaced whole. The `environment` block is rejected if sent: it cannot be edited here.

## Two-factor for every user

Off by default: dashboard users without two-factor are offered it at sign-in and may
skip it, unless the Users page requires it for them. Switched on, nobody can skip it:

- Saving it on signs out everyone who has not set up two-factor; they must set it up
  at their next sign-in. People who already have it stay signed in.
- You must have two-factor set up yourself to switch it on (`409` otherwise), so the
  switch never sends you back to the login page.
- Saving the form again while it is already on signs nobody out.
- The change is audited in `admin.settings.update` as `two_factor_for_everyone`, with
  `signed_out_users` when it was switched on.

Switch it on whenever the dashboard can be reached from beyond your LAN. Without
two-factor, a leaked password is enough to get in. See the
[threat model](../concepts/threat-model.md#optional-two-factor-on-the-dashboard).

## Rotating signing keys

**Rotate now** creates a new signing key immediately. Existing sessions keep working, because the previous key remains valid for verification for 24 hours plus one hour. Use it if you suspect a key was exposed.
