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
| [Backup and restore](operations/backup-restore.md) | Postgres, media volume, master key |
| [Key rotation](operations/key-rotation.md) | Provider keys, Turnstile, signing keys, master key, database password |
| [Retention](operations/retention.md) | How long data is kept and how to change it |
| [Monitoring and logs](operations/monitoring.md) | Health checks, logs, what to watch |
| [Troubleshooting](operations/troubleshooting.md) | Symptoms, causes, fixes |

## Komodo stack

1. Add the repo (or a file) as a Komodo resource and create a Stack with the compose path `deploy/compose.yaml`.
2. Paste the variables from `deploy/.env.example` into the stack environment. Generate the master key once:

    ```bash
    python -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"
    ```

3. Deploy. Startup order is automatic: Postgres, then `migrate` (one-shot), then `api-public`, `api-admin` and `worker`. If `migrate` fails, nothing else starts. Check its logs.

Only the dashboard publishes a host port (`DASHBOARD_BIND:DASHBOARD_PORT`). The full walkthrough is [Komodo stack](getting-started/komodo.md).

## First admin

Set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` before the first start. The account is created once. After you can sign in, remove the password from the environment and redeploy. Set up TOTP from the dashboard. See [First admin](getting-started/first-admin.md).

## Tunnel and Turnstile

Follow [Cloudflare setup](getting-started/cloudflare.md). The tunnel hostname must match `CHAT_DOMAIN`, and the Turnstile widget hostname must be that same domain. Add the keys as `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`.

## A routine

| When | Do |
|---|---|
| Daily (first week), then weekly | Look at [Overview](dashboard/overview.md): spend, blocks, pending review |
| Weekly | Read the `not_in_knowledge` rows and add knowledge |
| Monthly | Check the [backup](operations/backup-restore.md) restores. Check for a new release |
| After a model or prompt change | Re-run your [test sets](dashboard/test-sets.md) |
| After each release | Read the [changelog](changelog.md), then [upgrade](operations/upgrades.md) |

## Docker cheat sheet

```bash
docker compose -p scb ps                      # health of every service
docker compose -p scb logs -f api-public      # follow a service
docker compose -p scb logs migrate            # why did migrations fail?
docker compose -p scb exec api-admin scb-api healthcheck --port 8081
docker compose -p scb restart worker
docker volume ls | grep scb_                  # named volumes
```

The compose project name is `scb`, so networks and volumes carry the `scb_` prefix.
