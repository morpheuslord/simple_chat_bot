# Redis keyspace

Redis holds everything short-lived and everything that must be fast. Every key is prefixed `scb:` by `RedisStore.key()`. Redis is configured with append-only persistence and a snapshot every 60 seconds if at least one key changed, so a restart loses little.

!!! info "Raw IPs never appear in Redis"
    Keys use `ip_hash`, a keyed hash of the address (IPv6 addresses are first reduced to their /64). The key for the hash is derived from `APP_MASTER_KEY`.

```mermaid
flowchart LR
    subgraph Gateway
        CH["challenge:{id}"]
        SE["session:{sid}"]
        SQ["session:{sid}:seq"]
        HI["session:{sid}:hist"]
    end
    subgraph Abuse
        SC["score:{ip_hash}"]
        RA["rate:{kind}:{subject}:{window}"]
        BA["ban:{ip_hash}"]
        EX["exempt"]
    end
    subgraph Money
        SP["spend:{bot}:{yyyymmdd}"]
    end
    subgraph Jobs
        Q["job queue keys"]
    end
```

## Key families

| Key | Type | TTL | Written by | Purpose |
|---|---|---|---|---|
| `challenge:{id}` | hash or string | 120 s | challenge endpoint | `{challenge_id, nonce, bot_id, ip_hash, ua_hash, parent_origin}`. Consumed atomically on verify, so it works once. |
| `session:{sid}` | hash | 10 min idle, 30 min absolute | verify endpoint | The session record: bot, IP hash, UA hash, messages used, created and last-seen times. |
| `session:{sid}:seq` | integer | with the session | chat endpoint | Last accepted `X-Seq`. Advanced atomically so replays and parallel requests fail. |
| `session:{sid}:hist` | list | with the session | answer pipeline | Last K turns as serialised Pydantic AI messages. Sanitised on load. Deleted when the session ends. |
| `score:{ip_hash}` | number with timestamp | decays | AbuseGuard | Current score for an address. Decays with a half-life. |
| `rate:{kind}:{ip_hash or bot}:{window}` | counter | window length | gateway | Rate limit counters: messages per IP, challenges per IP, messages per bot per minute. |
| `spend:{bot}:{yyyymmdd}` | number | until after the day (UTC) | answer pipeline | Dollars spent today by that bot, compared with `daily_spend_cap_usd`. |
| `ban:{ip_hash}` | string | ban length | BanService | Mirror of active bans for fast checks. Rebuilt from Postgres at startup. |
| `exempt` | set | none | ExemptionList | Mirror of exempt networks. Rebuilt at startup. |
| job queue keys | list/stream | none | API and worker | Ingestion and crawl jobs. |

The admin API uses its own keys for login rate limiting and one-time TOTP code replay protection, with short TTLs (login limits last 15 minutes).

## Why Redis, not Postgres

- Counters and sequence numbers need atomic operations at request speed.
- Almost everything here is disposable. If Redis is wiped, visitors re-verify and scores reset, and bans are rebuilt from Postgres.

## What is durable elsewhere

| Lost from Redis | Effect | Recovery |
|---|---|---|
| Sessions and sequences | Visitors re-verify | automatic |
| Scores and rates | Counters restart from zero | automatic |
| Ban mirror | Rebuilt from `bans` at startup | automatic |
| Queued jobs | Pending ingestion jobs may need to be re-queued | use **Re-ingest** on the source |
| Spend counters | Daily cap counters reset | the cap restarts for that day |
