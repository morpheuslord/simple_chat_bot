# Network layout

The compose stack defines four networks. They exist to make one statement true: **the tunnel can reach the public API and nothing else.**

```mermaid
flowchart TB
    NET(("Internet"))
    subgraph edge["edge network"]
        CFD["cloudflared"]
        PUB1["api-public"]
    end
    subgraph frontend["frontend network"]
        DSH["dashboard"]
        ADM1["api-admin"]
    end
    subgraph backend["backend network (internal, no internet)"]
        PG[("postgres")]
        RD[("redis")]
        PUB2["api-public"]
        ADM2["api-admin"]
        WRK1["worker"]
    end
    subgraph egress["egress network (outbound internet)"]
        PUB3["api-public"]
        ADM3["api-admin"]
        WRK2["worker"]
    end
    NET --> CFD
    CFD --> PUB1
    DSH --> ADM1
    LAN["Host or LAN"] -->|"DASHBOARD_BIND:DASHBOARD_PORT"| DSH
    PUB2 --> PG & RD
    ADM2 --> PG & RD
    WRK1 --> PG & RD
    PUB3 --> NET
    ADM3 --> NET
    WRK2 --> NET
```

Note that `api-public`, `api-admin` and `worker` each appear on several networks. The diagram draws each membership separately.

## Membership table

| Service | edge | frontend | backend | egress |
|---|:---:|:---:|:---:|:---:|
| `cloudflared` | yes | | | |
| `api-public` | yes | | yes | yes |
| `api-admin` | | yes | yes | yes |
| `dashboard` | | yes | | |
| `worker` | | | yes | yes |
| `postgres` | | | yes | |
| `redis` | | | yes | |

## What each network is for

| Network | Purpose | Notes |
|---|---|---|
| `edge` | `cloudflared` reaches `api-public` | Only these two are on it. The tunnel cannot see the dashboard, admin API, database or Redis |
| `frontend` | `dashboard` reaches `api-admin` | The dashboard's host port lives here |
| `backend` | App containers reach Postgres and Redis | Declared `internal: true`: no route to the internet |
| `egress` | Outbound HTTPS | For LLM providers and Turnstile siteverify (`api-public`, `api-admin`), and for crawling (`worker`). The worker calls no model provider. |

## Why this matters

- **`CF-Connecting-IP` can be trusted.** The visitor IP is read only from that header, and only because `api-public` is reachable solely through `cloudflared`. Nothing else on any network can call it. The port is not published to the host.
- **A compromised public API cannot reach the dashboard.** They share no network.
- **Postgres and Redis cannot call out.** `backend` is internal.
- **The tunnel cannot be misconfigured into exposing the admin API.** Even if you added a public hostname that points at `api-admin:8081`, `cloudflared` cannot resolve it from the `edge` network.

## Ports

| Port | Service | Reachable from |
|---|---|---|
| 8080 | `api-public` | `edge` network only |
| 8081 | `api-admin` | `frontend` network only |
| 8080 (container) | `dashboard` | host `DASHBOARD_BIND:DASHBOARD_PORT` (default `127.0.0.1:8090`) |
| 5432 | `postgres` | `backend` only |
| 6379 | `redis` | `backend` only |

## Hardening applied to containers

| Setting | Applied to |
|---|---|
| `read_only: true` root filesystem | everything except Postgres (Redis, the API containers, the worker, the dashboard and `cloudflared`) |
| `tmpfs: /tmp` | API containers, worker (2 GB), dashboard |
| `cap_drop: ALL` | every service except Postgres (Redis and `api-admin` add back SETUID, SETGID, CHOWN) |
| `no-new-privileges` | all |
| Non-root user | API and worker images run as `app` (uid/gid 10001), the dashboard as the unprivileged nginx user. `api-admin` alone starts as root (`user: "0:0"`) so it can chown the media folder, then drops to `app` for good before migrating or serving; a non-root process keeps none of the added capabilities |
| Worker `cpus` and `memory` limits | `WORKER_CPUS`, `WORKER_MEMORY` |

## Exposing the dashboard

Keep it private. If you must reach it remotely, use a VPN, or a Cloudflare Tunnel route protected by Cloudflare Access. The stack keeps `cloudflared` off the dashboard network on purpose. See [Cloudflare setup](../getting-started/cloudflare.md#optional-dashboard-behind-cloudflare-access).
