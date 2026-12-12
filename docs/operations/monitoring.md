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
| Service health | `docker compose -p scb ps` (compose has health checks for `postgres`, `redis` and `api-admin`. The images add checks for `api-public`, `worker` and `dashboard`) |
| Public API | image healthcheck calls `scb-api healthcheck --port 8080`, which does `GET /healthz` on the container. The route checks Redis and Postgres and answers `{"status":"ok"}` or `503 {"status":"unhealthy"}`. It only answers callers that did not come through Cloudflare. Through the tunnel (any request with `CF-Connecting-IP`) it is a plain `404`, so you cannot monitor it from outside. |
| Admin API | `scb-api healthcheck --port 8081`, and `GET /healthz` on port 8081 returns `{"status":"ok"}`. It is at the root, not under `/api/v1`, and is skipped by the Cloudflare Access check. |
| Dashboard (nginx) | `GET /healthz` returns `ok`. The image healthcheck uses it. Through the dashboard port, `/api/...` is proxied to the admin API, so the admin `/healthz` is not reachable there. |
| Worker | image healthcheck calls `scb-worker healthcheck`: exit 0 when the worker's Redis heartbeat (refreshed every 15 s, expires after 60 s) is present, 1 with "worker heartbeat missing" otherwise |
| Postgres | `pg_isready -U scb -d scb` |
| Redis | `redis-cli ping` |

## Logs

```bash
docker compose -p scb logs -f api-public
docker compose -p scb logs --since 1h worker
docker compose -p scb logs api-admin    # migrations run here before it serves
```

Application logs never contain visitor messages, tokens, keys or full request bodies. Messages live only in the `requests` table. Each error response includes a `request_id` you can search for in the [Requests](../dashboard/requests.md) page and in the logs.

## What to watch

| Signal | Where | Means |
|---|---|---|
| Spend near the cap | Overview, Cost analysis | Traffic spike or abuse |
| Many `unavailable` replies | Overview | Provider down, key wrong, or cap reached |
| Many blocks and failed verifications | Overview, Requests | Bots hitting Turnstile |
| Failed sources, held items | Overview pending | Ingestion problems or review backlog |
| Worker unhealthy | `docker compose ps` | Heartbeat missing: the worker is down, stuck on a very long job, or cannot reach Redis |
| Worker memory high | `docker stats` | Large scan. Lower `WORKER_THREADS`, give the host more memory, or process fewer files at once |
| Disk usage growth | host | Request logs, media, the Postgres folder (all under `SCB_DATA_DIR`) |

## Tracing

Set `OTEL_EXPORTER_OTLP_ENDPOINT` (for example `http://collector:4318`) to export OpenTelemetry traces. Prompts and messages are excluded. The collector must be reachable from the containers. The default compose file does not pass the variable, so add it to the `environment` of `api-public`, `api-admin` and `worker` in an override file.

## Alerts you may want

- The stack's `docker compose ps` shows any service `unhealthy`.
- Daily spend over 80 percent of the cap.
- The tunnel is down: your chat hostname returns Cloudflare error 1033 or 502.
- Disk over 80 percent.

Your compose manager or a container monitor can alert on container state. Cloudflare can notify you about tunnel health, for both the chat and the console tunnel.
