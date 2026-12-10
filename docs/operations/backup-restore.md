# Backup and restore

Back up three things. Since 0.1.1 all persistent data lives in host folders under `SCB_DATA_DIR` (default `/root/simple_bot_data`): `postgres/`, `redis/` and `media/`.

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
| **Postgres** | Everything: bots, knowledge, vectors, request log, bans, settings | `pg_dump` |
| **Media folder** | Logos, bubble icons, uploaded knowledge files and extracted images (files on disk, with matching `media` rows in Postgres) | Archive `$SCB_DATA_DIR/media` |
| **`APP_MASTER_KEY`** | Without it, sealed provider keys, signing keys and TOTP secrets in a restored database are unreadable | Store in a password manager, **separately** from the dump |

Redis holds only disposable state (sessions, counters, mirrors, the ingestion queue). Backing it up is optional. See [Redis keyspace](../architecture/redis-keyspace.md#what-is-durable-elsewhere).

Replace `<project>` below with the compose project name. Komodo uses the stack name (for example `chatbot`); plain `docker compose` in `deploy/` uses `scb`.

## Postgres

```bash
docker compose -p <project> exec -T postgres pg_dump -U scb -Fc scb > scb-$(date +%F).dump
```

Use `pg_dump` while the stack runs. Do not copy `$SCB_DATA_DIR/postgres` from a running database: the files are only consistent while Postgres is stopped.

## Media folder

The files sit directly on the host, so a plain `tar` is enough (run as root, the folder belongs to uid 10001):

```bash
tar czf media-$(date +%F).tgz -C /root/simple_bot_data/media .
```

## Whole data folder (cold copy)

With the stack stopped, the entire `SCB_DATA_DIR` is a complete, consistent snapshot of Postgres, Redis and media:

```bash
docker compose -p <project> stop
tar czf simple_bot_data-$(date +%F).tgz -C /root simple_bot_data
docker compose -p <project> start
```

## Restore

```mermaid
flowchart TD
    A["New or empty stack<br/>same APP_MASTER_KEY"] --> B["Start postgres only"]
    B --> C["pg_restore into empty database"]
    C --> D["Restore media archive into SCB_DATA_DIR/media"]
    D --> E["Start the full stack at the same SCB_VERSION"]
    E --> F["Verify: sign in, test a question"]
```

1. Deploy the stack with the **same `APP_MASTER_KEY`** and a version that matches the backup (or older).
2. Start only Postgres.
3. Restore the dump into the empty database:

    ```bash
    cat scb-2026-12-09.dump | docker compose -p <project> exec -T postgres pg_restore -U scb -d scb --clean --if-exists
    ```

4. Restore media into the folder:

    ```bash
    mkdir -p /root/simple_bot_data/media
    tar xzf media-2026-12-09.tgz -C /root/simple_bot_data/media
    ```

    Ownership does not matter: `api-admin` hands every file to uid 10001 when it starts.

5. Start the full stack. Redis starts empty. Visitors simply re-verify, and the ban mirror rebuilds from Postgres at startup.

!!! danger "Wrong master key"
    With the wrong `APP_MASTER_KEY` the app starts, but provider keys, TOTP secrets and signing keys cannot be opened. You would need to re-enter provider keys and reset TOTP for everyone.

## Schedule and test

- Back up before every upgrade, and daily or weekly otherwise, depending on how much request history matters to you.
- Keep copies off the host.
- **Test a restore** on a spare machine at least once. A backup you have never restored is a hope, not a backup.

## What you can lose safely

Request logs are deleted after `RETENTION_DAYS` anyway. If you only care about bots and knowledge, you can dump selected tables. A full dump is simpler and recommended.
