# Operations

## Komodo stack

1. Add the repo (or a file) as a Komodo resource and create a Stack with the
   compose path `deploy/compose.yaml`.
2. Paste the variables from `deploy/.env.example` into the stack environment.
   Generate the master key once:

   ```bash
   python -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"
   ```

3. Deploy. Startup order is automatic: Postgres, then `migrate` (one-shot),
   then `api-public`, `api-admin` and `worker`. If `migrate` fails, nothing
   else starts; check its logs.

Only the dashboard publishes a host port (`DASHBOARD_BIND:DASHBOARD_PORT`).

## First admin

Set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` before the first
start. The account is created once. After you can sign in, remove the password
from the environment and redeploy. Set up TOTP from the dashboard.

## Tunnel and Turnstile

Follow [deploy/cloudflared/README.md](../deploy/cloudflared/README.md). The
tunnel hostname must match `CHAT_DOMAIN`, and the Turnstile widget hostname
must be that same domain. Add the keys as `TURNSTILE_SITE_KEY` and
`TURNSTILE_SECRET_KEY`.

## Backups

Back up three things:

- **Postgres** (all bots, knowledge, logs):

  ```bash
  docker compose exec -T postgres pg_dump -U scb -Fc scb > scb-$(date +%F).dump
  ```

  Restore into an empty database with `pg_restore -U scb -d scb --clean`.
- **Media volume** (logos, knowledge images). Archive the `scb_media` volume:

  ```bash
  docker run --rm -v scb_media:/data:ro -v "$PWD":/out alpine tar czf /out/media-$(date +%F).tgz -C /data .
  ```

- **`APP_MASTER_KEY`**, stored somewhere safe and separate. Without it,
  encrypted provider keys and signing keys in a restored database are useless.

Volume names carry the compose project prefix (`scb_`); check with `docker volume ls`.

## Upgrades

Set `SCB_VERSION` to the new version (for example `1.3.0`) and redeploy the
stack. Images are pulled, `migrate` runs first, then services restart. To roll
back, set the old version; downgrading across a schema migration needs a
database restore. Use `edge` only for testing.

## Key rotation

- **Provider and Turnstile keys:** change the environment variable, redeploy.
- **Session and media signing keys:** rotated by the worker on schedule; old
  keys stay valid until they retire.
- **`APP_MASTER_KEY`:** changing it makes sealed data unreadable. Do this only
  with the app's re-seal procedure, and keep the old key until it completes.
- **Postgres password:** change it in the database
  (`ALTER USER scb PASSWORD '...'`) and in `POSTGRES_PASSWORD`, then redeploy.

## Retention

`RETENTION_DAYS` (default 30) controls how long request logs and visitor
messages are kept. The worker deletes older rows daily. Lower it to keep less
data; the change applies on the next cleanup run.

## Troubleshooting

- `docker compose ps` shows health for each service.
- `api-public` unhealthy: check `migrate` logs and `DATABASE_URL` credentials.
- Chat works locally but not publicly: check the tunnel hostname points to
  `http://api-public:8080` and `CHAT_DOMAIN` matches.
