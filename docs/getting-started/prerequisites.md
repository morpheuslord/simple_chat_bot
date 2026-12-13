# Prerequisites

## What you need

| Requirement | Why | Notes |
|---|---|---|
| A Docker host | Runs the stack | Any Linux server, mini PC or VM. `linux/amd64` or `linux/arm64`. CPU only. |
| Docker Engine and Compose v2 | Runs `compose.yaml` | Check with `docker compose version`. A compose manager such as Portainer or Dockge also works. |
| A domain on Cloudflare | Hosts the tunnel and Turnstile | You need DNS for the domain managed by Cloudflare. |
| A Cloudflare account | Tunnel, Turnstile, optional WAF and Access | The free plan is enough. |
| An LLM provider account | Answers visitor questions | Any of the supported providers. See [Providers](../providers/index.md). |
| A host website | Where the bubble appears | Static sites work, for example Vercel. You only add one script tag. |

## Sizing

| Service | Memory | Notes |
|---|---|---|
| `postgres` | 256 MB to 1 GB | Grows with knowledge and request logs |
| `redis` | under 100 MB | |
| `api-public`, `api-admin` | 300 to 600 MB each | The local embedding model is loaded in the public API |
| `worker` | 1 to 4 GB | Docling and OCR are the heavy part. The compose file sets no memory limit. |
| `dashboard` | under 50 MB | |

Plan for a host with **8 GB of RAM** and about **15 GB of disk** for images, plus space for your documents and request logs. The worker image alone is several GB because the Docling, OCR and embedding models are baked in.

!!! note "Small ARM boards"
    A Raspberry Pi class board will run the chat path well. OCR of large scanned PDFs will be slow there. Lower `WORKER_THREADS` and be patient, or ingest heavy documents on a faster machine and restore.

## Networking

- **Outbound** HTTPS must work from the host: GHCR (image pulls), Cloudflare (tunnel), your LLM provider, Turnstile siteverify.
- **Inbound** needs nothing. The tunnel is outbound-only, so you open no firewall ports. Keep the host's firewall closed to the internet: the compose file publishes the dashboard and the public API on host ports for local use only.

## Decide before you start

| Decision | Default | See |
|---|---|---|
| Chat hostname | `chat.<your domain>` | [Cloudflare setup](cloudflare.md) |
| Dashboard exposure | `127.0.0.1` only | [Environment variables](../configuration/environment.md) |
| Version to run | an exact release, such as `1.0.0` | [Upgrades](../operations/upgrades.md) |
| Data folder | `./data` next to `compose.yaml` | [Docker Compose](docker-compose.md#3-choose-where-the-data-lives) |
| Provider and model | a cheap, no-thinking model | [Choosing cheap models](../providers/choosing-models.md) |
| Retention | 30 days | [Retention](../operations/retention.md) |

## Generate your secrets now

```bash
# Master key: base64 of 32 random bytes. Back it up somewhere separate.
python3 -c "import base64,secrets;print(base64.b64encode(secrets.token_bytes(32)).decode())"

# Database password
python3 -c "import secrets;print(secrets.token_urlsafe(24))"
```

!!! danger "Back up the master key"
    All sealed data (provider keys, signing keys, TOTP secrets) is encrypted with keys derived from `APP_MASTER_KEY`. If you lose it, those values are unreadable, even from a good database backup.
