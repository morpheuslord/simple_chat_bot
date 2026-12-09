# Web crawler

The worker has its own crawler. It fetches pages, and Docling converts the HTML.

```mermaid
flowchart TD
    S["Start URL"] --> F["Fetch"]
    F --> RB{"robots.txt allows?"}
    RB -->|no| SK["Skip"]
    RB -->|yes| PV{"Resolves to a private or internal address?"}
    PV -->|yes| SK
    PV -->|no| H{"Same host as start URL?"}
    H -->|no| SK
    H -->|yes| LIM{"Depth and page budget left?"}
    LIM -->|no| STOP["Stop"]
    LIM -->|yes| CV["Convert, chunk, screen, embed"]
    CV --> LINKS["Queue links found"]
    LINKS --> F
```

## Options

| Option | Range | Notes |
|---|---|---|
| Single page | | No `crawl` options: just that URL |
| `max_depth` | 0 to 5 | Links followed from the start page |
| `max_pages` | 1 to 500 | Total page budget |
| `use_sitemap` | on/off | Also read the site's sitemap |
| `recrawl_every_hours` | number or none | Scheduled re-crawl |

## Safety rules

| Rule | Why |
|---|---|
| `http` and `https` only | No `file:`, `ftp:` and others |
| `robots.txt` is respected | Be a good citizen |
| Same host as the start URL | A crawl cannot wander across the internet |
| Private and internal addresses are blocked | Stops a crawl being used to probe your own network (server-side request forgery) |
| Redirects are checked the same way | A public URL cannot redirect into your network |

If the start URL points at a private address, the source fails with a reason.

## Good crawl hygiene

- Start from a documentation index, not your homepage.
- Use a small `max_pages` first (20 to 50), review, then widen.
- Exclude noise: login pages, legal boilerplate and cookie banners add chunks that dilute retrieval. Prefer uploading clean exports of key pages.
- Re-crawl on a schedule only for pages that change.

## Crawled pages and the review queue

Crawled content goes through the same screening and review as files. Public pages still contain odd text (changelogs mentioning vulnerabilities, for instance), so check `needs_review`.
