# Backup and restore

Back up three things. All persistent data lives in host folders under `SCB_DATA_DIR`: `postgres/`, `redis/` and `media/`.

```mermaid
flowchart LR
    PG[("Postgres<br/>bots, knowledge, logs, bans")] --> B1["pg_dump"]
    MV[("SCB_DATA_DIR/media<br/>logos, knowledge images")] --> B2["tar archive"]
    MK["APP_MASTER_KEY"] --> B3["Password manager<br/>stored separately"]
    B1 --> OFF["Off-host storage"]
    B2 --> OFF
    B3 --> OFF
```

| What | Why | Method |
|---|---|---|
| **Postgres** | Everything: bots, knowledge, vectors, request log, bans, settings, the sealed console tunnel token | `pg_dump` |
| **Media folder** | Logos, bubble icons, uploaded knowledge files and extracted images (files on disk, with matching `media` rows in Postgres) | Archive `$SCB_DATA_DIR/media` |
| **`APP_MASTER_KEY`** | Without it, sealed provider keys, signing keys, TOTP secrets and the console tunnel token in a restored database are unreadable | Store in a password manager, **separately** from the dump |

Keep a copy of your `.env` too, so a restore starts with the same settings.

Redis holds only disposable state (sessions, counters, mirrors, the ingestion queue). Backing it up is optional. See [Redis keyspace](../architecture/redis-keyspace.md#what-is-durable-elsewhere).

Run the commands below from the folder that holds `compose.yaml`. They assume `SCB_DATA_DIR=./data`; with another path, put it in place of `./data`. With a compose manager, add `-p <project>` with the stack name it shows.

## Postgres

```bash
docker compose exec -T postgres pg_dump -U scb -Fc scb > scb-$(date +%F).dump
```

Use `pg_dump` while the stack runs. Do not copy `$SCB_DATA_DIR/postgres` from a running database: the files are only consistent while Postgres is stopped.

## Media folder

The files sit directly on the host, so a plain `tar` is enough (run as root, the folder belongs to uid 10001):

```bash
sudo tar czf media-$(date +%F).tgz -C ./data/media .
```

## Whole data folder (cold copy)

With the stack stopped, the entire `SCB_DATA_DIR` is a complete, consistent snapshot of Postgres, Redis and media:

```bash
docker compose stop
sudo tar czf scb-data-$(date +%F).tgz -C . data
docker compose start
```

To restore a cold copy, stop the stack, move the old folder aside, unpack the archive in its place and start the stack.

## Restore from a dump

```mermaid
flowchart TD
    A["New or empty stack<br/>same APP_MASTER_KEY"] --> B["Start postgres only"]
    B --> C["pg_restore into empty database"]
    C --> D["Restore media archive into SCB_DATA_DIR/media"]
    D --> E["Start the full stack at the same SCB_VERSION"]
    E --> F["Verify: sign in, test a question"]
```

1. Prepare the stack with the **same `APP_MASTER_KEY`** and a version that matches the backup (or older).
2. Start only Postgres: `docker compose up -d postgres`.
3. Restore the dump into the empty database:

    ```bash
    cat scb-2026-12-09.dump | docker compose exec -T postgres pg_restore -U scb -d scb --clean --if-exists
    ```

4. Restore media into the folder:

    ```bash
    sudo mkdir -p ./data/media
    sudo tar xzf media-2026-12-09.tgz -C ./data/media
    ```

    Ownership does not matter: `api-admin` hands every file to uid 10001 when it starts.

5. Start the full stack with `docker compose up -d`. Redis starts empty. Visitors simply re-verify, and the ban mirror rebuilds from Postgres at startup. Admins sign in again.

!!! danger "Wrong master key"
    With the wrong `APP_MASTER_KEY` the app starts, but provider keys, TOTP secrets, signing keys and the console tunnel token cannot be opened. You would need to re-enter provider keys and the tunnel token, and reset TOTP for everyone.

## Schedule and test

- Back up before every upgrade, and daily or weekly otherwise, depending on how much request history matters to you.
- Keep copies off the host.
- **Test a restore** on a spare machine at least once. A backup you have never restored is a hope, not a backup.

## What you can lose safely

Request logs are deleted after `RETENTION_DAYS` anyway. If you only care about bots and knowledge, you can dump selected tables. A full dump is simpler and recommended.
