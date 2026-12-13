# Redis keyspace

Redis holds everything short-lived and everything that must be fast. Every key is prefixed `scb:` by `RedisStore.key()`. Redis is configured with append-only persistence and a snapshot every 60 seconds if at least one key changed, so a restart loses little.

!!! info "Raw IPs never appear in Redis"
    Keys use `ip_hash`, a keyed hash of the address (IPv6 addresses are first reduced to their /64). The key for the hash is derived from `APP_MASTER_KEY`.

```mermaid
flowchart LR
    subgraph Gateway
        CH["challenge:{id}"]
        SE["session:{sid}"]
        HI["session:{sid}:hist"]
    end
    subgraph Abuse
        SC["score:{ip_hash}"]
        RV["reverify_after:{ip_hash}"]
        SG["signals:{ip_hash}, good_replies:{ip_hash}"]
        RA["rate:{kind}:{subject}:{window}"]
        BA["bans, bans:version"]
        EX["exempt, exempt:version"]
    end
    subgraph Money
        SP["spend:{bot_id or test}:{yyyymmdd}"]
    end
    subgraph Jobs
        Q["ingest:pending, queued,<br/>processing, attempts, dead"]
        W["worker:heartbeat, worker:lock:{task}"]
    end
    subgraph AdminKeys["Admin API"]
        AD["admin:pending, login-fail, totp:used"]
    end
```

## Key families

| Key | Type | TTL | Written by | Purpose |
|---|---|---|---|---|
| `challenge:{id}` | string (JSON) | 240 s (twice the 120 s challenge life, so an honest slow visitor sees "expired" rather than "unknown") | session challenge | `{challenge_id, nonce, bot_id, ip_hash, ua_hash, parent_origin, expires_at}`. Taken with `GETDEL` on verify, so it works once. Expiry is decided from `expires_at`. |
| `session:{sid}` | hash | idle timeout (10 min), never past the absolute limit (30 min) | verify, then every chat message | Fields `bot`, `ip`, `ua`, `origin`, `created`, `seen`, `seq` (last accepted `X-Seq`), `left` (messages left). One Lua script checks and advances it atomically, so replays and parallel requests fail. |
| `session:{sid}:hist` | list | with the session | chat route | Last K turns as JSON `{user, bot}`. Deleted when the session ends. |
| `score:{ip_hash}` | hash `v`, `t` | 12 half-lives | AbuseGuard | Current score and the time it was last updated. Decays with a half-life. |
| `signals:{ip_hash}` | list (JSON) | the evidence window (`signal_window_s`, 1 h), refreshed on each push | AbuseGuard | The newest 50 scored events of the address, each `{event, strength, points, at}`. Read to decide whether a ban has enough hard or medium evidence. Cleared when a ban is lifted as a mistake. |
| `good_replies:{ip_hash}` | sorted set | 24 h | AbuseGuard | One member per normal answered reply in the last 24 hours (at most 1000). Enough of them make the address trusted. |
| `reverify_after:{ip_hash}` | string (timestamp) | one absolute session life | AbuseGuard | Set when an address reaches the throttle or ban threshold. Sessions created before it must verify again. |
| `rate:{kind}:{subject}:{window}` | counter | window length plus 1 s | gateway | Fixed-window limits. Kinds: `chat` and `challenge` (per `ip_hash`), `throttle` (per `ip_hash`, while throttled) and `bot` (per bot id, per minute). |
| `spend:{bot_id}:{yyyymmdd}` and `spend:test:{yyyymmdd}` | integer (micro-dollars) | 2 days | answer pipeline | Spend today by that bot, or by all test runs together. Compared with `daily_spend_cap_usd` or `test_spend_cap_usd`. Rebuilt from `stage_usage` when missing. |
| `bans` and `bans:version` | hash (ban id to JSON) and counter | none | BanService | Mirror of bans in force. Every process reloads its in-memory list when the version moves. Rebuilt from Postgres at startup. |
| `exempt` and `exempt:version` | set and counter | none | ExemptionList | Mirror of exempt networks, reloaded the same way. Rebuilt at startup. |
| `ingest:pending` | list | none | API and worker | Source ids waiting to run. |
| `ingest:queued` | set | none | API and worker | Ids in `pending`, so one source is never queued twice. |
| `ingest:processing` | sorted set | none | worker | Claimed ids, scored by when the claim expires (visibility timeout 300 s, extended every 60 s while a job runs). |
| `ingest:attempts` | hash | none | worker | How many times each job was tried and lost or retried. |
| `ingest:dead` | list | none | worker | Ids given up on after 3 attempts. Their source is marked `failed`. |
| `cache:{bot_id}:gen` | counter | none | admin API, worker | The bot's answer-cache generation. One `INCR` (knowledge change, bot saved, Clear cache) hides every older entry; they expire on their own. |
| `cache:{bot_id}:stats` | hash | 400 days | answer pipeline | `hits`, `misses`, `cleared_at` for the dashboard. No message text. |
| `cache:{bot_id}:{gen}:{fp}:e:{sha256}` | string (JSON) | `ttl_hours`, never past `RETENTION_DAYS` | answer pipeline | One cached answer: the reply as sent, the question text (300 characters at most, shown to admins), its creation time. `fp` fingerprints the bot's name and config. |
| `cache:{bot_id}:{gen}:{fp}:idx`, `:vec`, `:hits`, `:ver` | sorted set, hash, hash, counter | same | answer pipeline | Entries by creation time (the oldest are evicted past `max_entries`), question vectors, per-entry hits, and a version that tells processes to reload the vectors. |
| `worker:heartbeat` | string (time) | 60 s | worker | Refreshed every 15 s. `scb-worker healthcheck` looks for it. |
| `worker:lock:recrawl`, `worker:lock:retention` | string | 90 percent of the task interval | worker | Keeps several workers from running the same scheduled task at once. |
| `admin:pending:{hash}`, `admin:pending-attempts:{hash}` | string, counter | 5 min | admin API | Password passed, TOTP not yet. |
| `admin:login-fail:acct:{ip}:{digest}`, `admin:login-fail:ip:{ip}` | counter | 15 min | admin API | Login rate limiting. |
| `admin:totp:used:{admin_id}:{code}` | string | a few steps | admin API | One-time code replay protection. |

The raw IP never appears in a key of the gateway families. The admin login counters use the sign-in address, because they never leave the admin network.

## Why Redis, not Postgres

- Counters and sequence numbers need atomic operations at request speed.
- Almost everything here is disposable. If Redis is wiped, visitors re-verify and scores reset, and bans are rebuilt from Postgres.

## What is durable elsewhere

| Lost from Redis | Effect | Recovery |
|---|---|---|
| Sessions and sequences | Visitors re-verify | automatic |
| Scores, signals, good replies and rates | Counters restart from zero; trust is earned again | automatic |
| Ban mirror | Rebuilt from `bans` at startup | automatic |
| Queued jobs | With append-only persistence they normally survive a restart. A claim that was in flight is picked up again after the 300 s visibility timeout. If the queue is lost, pending jobs may need to be re-queued | use **Re-ingest** on the source |
| Spend counters | Rebuilt from `stage_usage` the next time they are read | automatic, nothing is lost |
