# Architecture

The platform is a small compose stack: one public API, one admin API, one worker, one dashboard, Postgres, Redis and a Cloudflare Tunnel connector.

```mermaid
flowchart TB
    subgraph Internet
        VIS["Visitors"]
        OWN["You"]
    end
    subgraph Cloudflare
        TS["Turnstile"]
        WAF["Optional WAF"]
        TUN["Tunnel edge"]
    end
    subgraph Homelab["Homelab compose stack"]
        CFD["cloudflared"]
        PUB["api-public"]
        ADM["api-admin"]
        DSH["dashboard"]
        WRK["worker"]
        PG[("postgres")]
        RD[("redis")]
        MED[("media folder")]
    end
    LLM["LLM providers"]
    VIS --> WAF --> TUN --> CFD --> PUB
    VIS -.-> TS
    OWN -->|"127.0.0.1 or LAN"| DSH --> ADM
    PUB --> PG & RD & MED
    ADM --> PG & RD & MED
    WRK --> PG & RD & MED
    PUB -->|"HTTPS"| LLM
    ADM -->|"HTTPS"| LLM
```

| Page | Contents |
|---|---|
| [Components](components.md) | What each container does, with a C4-style component view |
| [Network layout](network.md) | The four compose networks and what sits on each |
| [Process roles](process-roles.md) | `public`, `admin` (which runs migrations), the worker, and dropping root at start-up |
| [Data model](data-model.md) | Every Postgres table, with an ER diagram |
| [Redis keyspace](redis-keyspace.md) | Every Redis key family, with TTLs |

## Design principles

- **Small public surface.** The public process contains only the routes in the [Public API](../api/public.md). Admin routes are not mounted there at all, so a routing mistake cannot expose them.
- **Images only.** Nothing is built on the homelab. Komodo pulls images and runs them.
- **Secrets from the environment.** Provider keys are sealed in Postgres with a key derived from `APP_MASTER_KEY`. The dashboard shows whether secrets are set, never their values.
- **One owner per installation.** Many bots, one owner. It is not a multi-customer SaaS.
- **CPU only.** No GPU is assumed. Models are small and baked into images.
