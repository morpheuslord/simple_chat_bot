# Monitoring and logs

## Health

```mermaid
flowchart LR
    CP["docker compose ps"] --> H["healthy / unhealthy per service"]
    HC["scb-api healthcheck"] --> H
    DB["Dashboard Overview"] --> T["Traffic, blocks, spend, pending work"]
    RL["Requests page"] --> D["Individual events"]
    OT["OpenTelemetry (optional)"] --> TR["Traces"]
```

| Check | Command or place |
|---|---|
| Service health | `docker compose -p scb ps` |
| Public API | image healthcheck calls `scb-api healthcheck --port 8080` |
| Admin API | `scb-api healthcheck --port 8081`, and `GET /api/v1/healthz` returns `{"status":"ok"}` |
| Dashboard | `GET /healthz` returns `ok` |
| Postgres | `pg_isready -U scb -d scb` |
| Redis | `redis-cli ping` |

## Logs

```bash
docker compose -p scb logs -f api-public
docker compose -p scb logs --since 1h worker
docker compose -p scb logs migrate
```

Application logs never contain visitor messages, tokens, keys or full request bodies. Messages live only in the `requests` table. Each error response includes a `request_id` you can search for in the [Requests](../dashboard/requests.md) page and in the logs.

## What to watch

| Signal | Where | Means |
|---|---|---|
| Spend near the cap | Overview, Cost analysis | Traffic spike or abuse |
| Many `unavailable` replies | Overview | Provider down, key wrong, or cap reached |
| Many blocks and failed verifications | Overview, Requests | Bots hitting Turnstile |
| Failed sources, held items | Overview pending | Ingestion problems or review backlog |
| Worker memory near the limit | `docker stats` | Large scan. Raise `WORKER_MEMORY` or process fewer files at once |
| Disk usage growth | host | Request logs, media, Postgres volume |

## Tracing

Set `OTEL_EXPORTER_OTLP_ENDPOINT` (for example `http://collector:4318`) to export OpenTelemetry traces. Prompts and messages are excluded. The collector must be reachable from the `egress` network.

## Alerts you may want

- The stack's `docker compose ps` shows any service `unhealthy`.
- Daily spend over 80 percent of the cap.
- The tunnel is down: your chat hostname returns Cloudflare error 1033 or 502.
- Disk over 80 percent.

Komodo can alert on container state. Cloudflare can notify you about tunnel health.
