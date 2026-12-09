# Settings

Install-wide settings. Changes apply immediately.

| Section | Fields | Reference |
|---|---|---|
| Gateway policy | Score half-life, warn, throttle and ban thresholds, throttle seconds, ban ladder, permanent-flag rule | [Gateway policy](../configuration/gateway-policy.md) |
| Answer mode | `single_pass` | [Answer mode](../configuration/answer-mode.md) |
| Test spend cap | Daily USD cap for the playground and test sets | [Rate limits](../configuration/rate-limits.md) |
| Default limits | Limits applied to newly created bots | [Bot settings](../configuration/bot-settings.md#limits) |
| Environment (read only) | Chat domain, retention days, Turnstile site key, whether secrets are set, whether Cloudflare Access is on | [Environment variables](../configuration/environment.md) |
| Signing keys | **Rotate now** | [Key rotation](../operations/key-rotation.md) |

## Read-only environment panel

The dashboard shows what the running containers were started with, so you can confirm configuration without opening Komodo. Secrets appear only as **set** or **not set**.

```mermaid
flowchart LR
    ENV["Environment"] --> API["api-admin"]
    API --> UI["Settings page<br/>chat_domain, retention_days,<br/>turnstile_site_key,<br/>turnstile_secret_set, master_key_set,<br/>cloudflare_access_enabled"]
```

## Updating

Each section you save is replaced whole. The `environment` block is rejected if sent: it cannot be edited here.

## Rotating signing keys

**Rotate now** creates a new signing key immediately. Existing sessions keep working, because the previous key remains valid for verification for 24 hours plus one hour. Use it if you suspect a key was exposed.
