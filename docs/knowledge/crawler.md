# Web crawler

The worker has its own crawler. It fetches pages, strips menus, headers, footers, cookie banners and blocks that repeat across the crawl, then Docling converts the main content. Every link on a page (menus included) is kept on the source as link data with its anchor text, so navigation is not lost, it just does not become chunks. See [Ingestion](../flows/ingestion.md) for the clean-up rules.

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
| Single page | | No `crawl` options: just that URL (it is still checked against `robots.txt`) |
| `max_depth` | 0 to 5, default 1 | Links followed from the start page |
| `max_pages` | 1 to 500, default 50 | Total page budget |
| `use_sitemap` | on/off, default off | Also read the site's sitemap (up to 5 child sitemaps), queued at the deepest level |
| `recrawl_every_hours` | 1 to 2160, or none | Scheduled re-crawl. The worker checks every 5 minutes |

Fixed limits: 5 MB per page, 15 s per request, at most 5 redirects, 0.2 s pause between pages, HTML pages only (links to files such as PDF, images, scripts and archives are skipped). The crawler identifies itself as `SourceLockedBot-Crawler/1.0`.

## Safety rules

| Rule | Why |
|---|---|
| `http` and `https` only | No `file:`, `ftp:` and others |
| `robots.txt` is respected | Be a good citizen |
| Same host as the start URL | A crawl cannot wander across the internet |
| Private and internal addresses are blocked | Stops a crawl being used to probe your own network (server-side request forgery). The host name is resolved first and the connection goes to the checked address, so a name cannot flip to an internal one |
| Redirects are checked the same way, and a redirect to another host is skipped | A public URL cannot redirect into your network |

If the start URL points at a private address, is blocked by `robots.txt`, or cannot be fetched, the source fails with a reason. A failing page later in the crawl is skipped and noted in the source's warnings.

## Good crawl hygiene

- Start from a documentation index, not your homepage.
- Use a small `max_pages` first (20 to 50), review, then widen.
- Exclude noise: login pages and legal boilerplate still add chunks that dilute retrieval (menus, footers and cookie banners are removed automatically). Prefer uploading clean exports of key pages.
- Re-crawl on a schedule only for pages that change.

## Crawled pages and the review queue

Crawled content goes through the same screening and review as files. Public pages still contain odd text (changelogs mentioning vulnerabilities, for instance), so check `needs_review`.
