# Retention

`RETENTION_DAYS` (default 30) controls how long request logs and visitor messages are kept.

```mermaid
flowchart LR
    S["Worker scheduler<br/>daily"] --> Q["Delete requests older than RETENTION_DAYS"]
    Q --> U["stage_usage rows for them go too"]
    Q --> X["Bans: evidence kept while ban is active"]
```

| Data | Retention |
|---|---|
| `requests` rows (messages, replies, IPs, countries, details) | `RETENTION_DAYS` |
| `stage_usage` rows tied to those requests | Deleted with them |
| Ban evidence rows | Kept while the ban is active, even if older than the limit |
| Redis state | TTLs: minutes to days. No raw IPs. |
| Bots, knowledge, prices, settings | Not subject to retention |

## Changing it

Set `RETENTION_DAYS` in the environment and redeploy. The change applies on the next daily cleanup. Lowering it removes older rows then. Raising it only keeps rows from now on, and cannot bring back deleted ones.

## Choosing a value

| Need | Value |
|---|---|
| Minimal personal data | 7 to 14 |
| Typical abuse triage | 30 (default) |
| Analysing seasonal trends | 90 or more, with a privacy notice that says so |

## Aggregates survive

Cost and traffic reports are computed from rows in range. When rows expire, so do the figures for that period. Export numbers you need to keep before they age out.

## Deleting one person's data

Delete their rows by IP or session with SQL:

```bash
docker compose -p scb exec postgres psql -U scb -d scb \
  -c "DELETE FROM requests WHERE ip = '203.0.113.7';"
```

Check the [Requests](../dashboard/requests.md) page first to confirm what will go.

## Notice to visitors

Make sure each bot's privacy notice states the retention period you actually use. See [Privacy](../concepts/privacy.md).
