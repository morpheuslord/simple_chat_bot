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
| IP lookups | AbuseIPDB API key, how many days of reports to count | [IP lookups](#ip-lookups-abuseipdb) |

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

## IP lookups (AbuseIPDB)

With an [AbuseIPDB](https://www.abuseipdb.com/) API key, the request log and the bans
page can show who is behind an address: AbuseIPDB's abuse confidence score (0 to 100),
how many reports and reporters it has, when it was last reported, the country, ISP,
domain and usage type (hosting, residential and so on), whether it is a Tor exit, and
the report categories that come up most. Reporters' comments are never shown or kept.

It only looks addresses up. Nothing is ever reported to AbuseIPDB from here.

- **The key.** Paste it here, or set `ABUSEIPDB_API_KEY` in the
  [environment](../configuration/environment.md). The environment key wins; a key saved
  here is then kept but not used until the variable is removed. The saved key is sealed
  with the install's master key, like the remote console's tunnel token. The page only
  ever shows its last four characters and where it came from (`env` or `dashboard`).
  Saving an empty key removes the saved one.
- **Days of reports.** How far back AbuseIPDB counts reports, 1 to 365 days (90 by
  default).
- **Cache.** Each answer is kept for a day, per address and number of days, because the
  free AbuseIPDB plan allows 1000 lookups a day. **Refresh** on a lookup asks again.
  Changing the key or the number of days starts a fresh cache.
- **Which addresses.** Only one public address at a time. Private, loopback, link-local,
  reserved, multicast and documentation addresses and network ranges are refused
  (`400 invalid_ip`), and IPv4-mapped IPv6 such as `::ffff:10.0.0.1` counts as the IPv4
  address inside it.
- **Who can use it.** Seeing the key's status needs `settings: view`, changing it needs
  `settings: edit`, and a lookup needs `requests: view`. Changes are audited as
  `admin.ip_intel.settings`, with the changed field names but never the key.

| Error code | HTTP | Meaning |
|---|---|---|
| `invalid_ip` | 400 | Not one single public address. |
| `ip_intel_not_configured` | 409 | No key in the environment or the dashboard, or the saved one cannot be opened with this master key. |
| `ip_intel_rate_limited` | 429 | AbuseIPDB's limit was reached. `Retry-After` gives the wait in seconds when AbuseIPDB sent one. |
| `ip_intel_key_rejected` | 502 | AbuseIPDB refused the key (HTTP 401 or 403). |
| `ip_intel_unavailable` | 502 | AbuseIPDB timed out, could not be reached, answered with an error, or sent something unreadable or too large. |

The server only ever talks to `api.abuseipdb.com` over HTTPS for this, with 5-second
timeouts, no redirects and a cap on the answer's size.

## Rotating signing keys

**Rotate now** creates a new signing key immediately. Existing sessions keep working, because the previous key remains valid for verification for 24 hours plus one hour. Use it if you suspect a key was exposed.
