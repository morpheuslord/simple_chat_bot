# Operations

Day-to-day running of the stack. The deployment itself is covered in [Getting started](getting-started/index.md).

```mermaid
flowchart LR
    D["Deploy"] --> R["Run"]
    R --> M["Monitor"]
    M --> U["Upgrade"]
    U --> R
    R --> B["Back up"]
    B --> RE["Restore when needed"]
    R --> K["Rotate keys"]
    R --> T["Troubleshoot"]
```

| Page | Covers |
|---|---|
| [Upgrades](operations/upgrades.md) | Bumping `SCB_VERSION`, rollback, migrations |
| [Backup and restore](operations/backup-restore.md) | Postgres, the `SCB_DATA_DIR` folder, master key |
| [Key rotation](operations/key-rotation.md) | Provider keys, Turnstile, signing keys, master key, database password |
| [Retention](operations/retention.md) | How long data is kept and how to change it |
| [Monitoring and logs](operations/monitoring.md) | Health checks, logs, what to watch |
| [Troubleshooting](operations/troubleshooting.md) | Symptoms, causes, fixes |

## The compose stack

1. Put `compose.yaml` and `.env` (from `env.example`) in one folder and fill in `.env`, including `SCB_DATA_DIR`. Generate the master key once:

    ```bash
    python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"
    ```

2. Run `docker compose up -d`. Startup order is automatic: Postgres and Redis, then `api-admin` (it migrates the database, then serves), then `api-public`, `worker`, `dashboard` and `console-tunnel` once `api-admin` is healthy, then the `cloudflared` chat tunnel. If the migration fails, `api-admin` never turns healthy and nothing else starts. Check its logs. Data lives in host folders under `SCB_DATA_DIR`.

The dashboard publishes `DASHBOARD_BIND:DASHBOARD_PORT` and the public API publishes `PUBLIC_API_PORT`, both for local use. The full walkthrough is [Deploy with Docker Compose](getting-started/docker-compose.md).

## First admin

Set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` before the first start. The account is created once. After you can sign in, remove the password from `.env` and run `docker compose up -d`. Set up TOTP and make [recovery codes](dashboard/security.md#recovery-codes) from the dashboard. See [First admin](getting-started/first-admin.md).

## Tunnel and Turnstile

Follow [Cloudflare setup](getting-started/cloudflare.md). The tunnel hostname must match `CHAT_DOMAIN`, and the Turnstile widget hostname must be that same domain. Add the keys as `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`.

## A routine

| When | Do |
|---|---|
| Daily (first week), then weekly | Look at [Overview](dashboard/overview.md): spend, blocks, pending review |
| Weekly | Read the `not_in_knowledge` rows and add knowledge |
| Monthly | Check the [backup](operations/backup-restore.md) restores. Check for a new release. Review [signed-in devices](dashboard/security.md#signed-in-devices) |
| After a model or prompt change | Re-run your [test sets](dashboard/test-sets.md) |
| After each release | Read the [changelog](changelog.md), then [upgrade](operations/upgrades.md) |

## Docker cheat sheet

```bash
docker compose -p scb ps                      # health of every service
docker compose -p scb logs -f api-public      # follow a service
docker compose -p scb logs api-admin          # did migrations finish? ("database is up to date")
docker compose -p scb exec api-admin scb-api healthcheck --port 8081
docker compose -p scb restart worker
ls -ln ./data                                 # postgres/, redis/, media/ (your SCB_DATA_DIR)
```

The compose project name is `scb` (a compose manager may use its stack name instead), so the default network is `scb_default`. Data is in bind-mounted host folders, not named volumes.
