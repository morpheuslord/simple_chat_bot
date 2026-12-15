# Network layout

The compose file is the simple default stack: every service joins the one
default network that Docker Compose creates for the project (`scb_default` for
plain `docker compose`). Services find each other by service name, such as
`postgres`, `redis`, `api-admin` or `dashboard`. Only the two tunnels carry
traffic from the internet, and only the hostnames you add in Cloudflare are
reachable through them.

```mermaid
flowchart TB
    NET(("Internet"))
    subgraph default["default compose network"]
        CFD["cloudflared<br/>chat tunnel"]
        CON["console-tunnel<br/>optional"]
        PUB["api-public :8080"]
        ADM["api-admin :8081"]
        DSH["dashboard :8080 local<br/>:8088 console"]
        WRK["worker"]
        PG[("postgres :5432")]
        RD[("redis :6379")]
    end
    NET -->|"chat.example.com"| CFD --> PUB
    NET -->|"console.example.com"| CON -->|":8088"| DSH
    LAN["Host or LAN"] -->|"DASHBOARD_BIND:DASHBOARD_PORT"| DSH
    HOST["Host"] -->|"PUBLIC_API_PORT"| PUB
    DSH --> ADM
    PUB & ADM & WRK --> PG & RD
    PUB & ADM & WRK -->|"outbound HTTPS"| NET
```

## Ports

| Port | Service | Reachable from |
|---|---|---|
| 8080 | `api-public` | the compose network, and the host on `PUBLIC_API_PORT` (default `8080`) |
| 8081 | `api-admin` | the compose network only |
| 8080 (container) | `dashboard`, local listener | the host on `DASHBOARD_BIND:DASHBOARD_PORT` (default `127.0.0.1:8090`) |
| 8088 (container) | `dashboard`, console listener | the host on `CONSOLE_BIND:CONSOLE_PORT` (default `127.0.0.1:8095`; set the LAN IP), used by `console-tunnel` |
| 5432 | `postgres` | the compose network only |
| 6379 | `redis` | the compose network only |

## What keeps it private

- **Cloudflare decides what is public.** The chat tunnel's only public hostname
  points at `http://api-public:8080`. The console tunnel's only public hostname
  points at the console listener, `http://<CONSOLE_BIND>:<CONSOLE_PORT>`. Because every service shares one network,
  a connector could reach any of them, so never add other hostnames to either
  tunnel.
- **Two host ports, both for local use.** The dashboard binds to `127.0.0.1` by
  default. The public API's host port is there for testing on the host. Keep
  the host's firewall closed to the internet; visitors use the tunnel.
- **The visitor address comes from Cloudflare.** `api-public` reads
  `CF-Connecting-IP` only from peers in private address ranges, such as the
  connector on the compose network. A request from a public address can't set
  it.
- **Two dashboard listeners.** Port 8080 is the local listener and strips any
  `CF-*` and `X-SCB-Route` headers, so nothing on your network can pretend to be
  a console request. Port 8088 is published only on `CONSOLE_BIND` (the LAN IP, never public). Everything that
  arrives there counts as a console request: it is refused while remote access
  is off, and needs a Cloudflare Access token when Access is set.
- **Outbound traffic.** `api-public` and `api-admin` call LLM providers and
  Turnstile siteverify. The worker downloads crawled pages and the price list.
  The worker calls no model provider.

## Users inside the containers

The API and worker images run as `app` (uid/gid 10001), and the dashboard as the
unprivileged nginx user. `api-admin` alone starts as root (`user: "0:0"`) so it
can hand the media folder to `app`, then switches to `app` for good before it
migrates or serves. See [Process roles](process-roles.md#starting-as-root-then-dropping-it).

## Exposing the dashboard

Keep it private on your network. To reach it from anywhere, turn on the
[remote console](../getting-started/remote-console.md). A VPN to your network
also works.
