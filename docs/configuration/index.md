# Configuration

Configuration lives in three places. Knowing which is which saves a lot of confusion.

```mermaid
flowchart LR
    ENV["Environment variables<br/>secrets and deployment"] --> APP["Application"]
    SET["Install-wide settings<br/>settings table, dashboard"] --> APP
    BOT["Per-bot config<br/>bots.config, dashboard"] --> APP
```

| Where | Holds | Change it by | Needs restart |
|---|---|---|---|
| Environment | Secrets, domain, retention, deployment knobs | Edit the stack environment, redeploy | Yes |
| Install-wide settings | Gateway policy, answer mode, test spend cap, default limits | Dashboard **Settings** | No |
| Per-bot config | Persona, origins, look, models, limits, messages, score weights | Dashboard **Bots** | No |

| Page | Contents |
|---|---|
| [Environment variables](environment.md) | Every variable, type, default |
| [Bot settings](bot-settings.md) | Every field of a bot |
| [Gateway policy](gateway-policy.md) | Score thresholds, decay, ban ladder |
| [Score weights](score-weights.md) | Event weights |
| [Rate limits](rate-limits.md) | Per-IP, per-bot and per-session limits |
| [Answer mode](answer-mode.md) | `single_pass` and the reserved mode |

!!! info "Secrets never come from the database"
    Provider API keys are the one exception, because they are entered in the dashboard. They are sealed with AES-256-GCM using a key derived from `APP_MASTER_KEY`, and bound to their provider row. Turnstile keys, the master key, the database password and the tunnel token come **only** from the environment.
