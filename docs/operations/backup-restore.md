# Backup and restore

Back up three things.

```mermaid
flowchart LR
    PG[("Postgres<br/>bots, knowledge, logs, bans")] --> B1["pg_dump"]
    MV[("media volume<br/>logos, knowledge images")] --> B2["tar archive"]
    MK["APP_MASTER_KEY"] --> B3["Password manager<br/>stored separately"]
    B1 --> OFF["Off-host storage"]
    B2 --> OFF
    B3 --> OFF
```

| What | Why | Method |
|---|---|---|
| **Postgres** | Everything: bots, knowledge, vectors, request log, bans, settings | `pg_dump` |
| **Media volume** | Logos, bubble icons, uploaded knowledge files and extracted images (files on disk, with matching `media` rows in Postgres) | Archive the `scb_media` volume |
| **`APP_MASTER_KEY`** | Without it, sealed provider keys, signing keys and TOTP secrets in a restored database are unreadable | Store in a password manager, **separately** from the dump |

Redis holds only disposable state (sessions, counters, mirrors, the ingestion queue). Backing it up is optional. See [Redis keyspace](../architecture/redis-keyspace.md#what-is-durable-elsewhere).

## Postgres

```bash
docker compose -p scb exec -T postgres pg_dump -U scb -Fc scb > scb-$(date +%F).dump
```

## Media volume

```bash
docker run --rm -v scb_media:/data:ro -v "$PWD":/out alpine \
  tar czf /out/media-$(date +%F).tgz -C /data .
```

Volume names carry the compose project prefix (`scb_`). Check with `docker volume ls`.

## Restore

```mermaid
flowchart TD
    A["New or empty stack<br/>same APP_MASTER_KEY"] --> B["Start postgres only"]
    B --> C["pg_restore into empty database"]
    C --> D["Restore media archive into volume"]
    D --> E["Start the full stack at the same SCB_VERSION"]
    E --> F["Verify: sign in, test a question"]
```

1. Deploy the stack with the **same `APP_MASTER_KEY`** and a version that matches the backup (or older).
2. Start only Postgres.
3. Restore the dump into the empty database:

    ```bash
    cat scb-2026-12-09.dump | docker compose -p scb exec -T postgres pg_restore -U scb -d scb --clean --if-exists
    ```

4. Restore media into the volume:

    ```bash
    docker run --rm -v scb_media:/data -v "$PWD":/in alpine tar xzf /in/media-2026-12-09.tgz -C /data
    ```

5. Start the full stack. Redis starts empty. Visitors simply re-verify, and the ban mirror rebuilds from Postgres at startup.

!!! danger "Wrong master key"
    With the wrong `APP_MASTER_KEY` the app starts, but provider keys, TOTP secrets and signing keys cannot be opened. You would need to re-enter provider keys and reset TOTP for everyone.

## Schedule and test

- Back up before every upgrade, and daily or weekly otherwise, depending on how much request history matters to you.
- Keep copies off the host.
- **Test a restore** on a spare machine at least once. A backup you have never restored is a hope, not a backup.

## What you can lose safely

Request logs are deleted after `RETENTION_DAYS` anyway. If you only care about bots and knowledge, you can dump selected tables. A full dump is simpler and recommended.
