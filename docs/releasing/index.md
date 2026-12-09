# Releasing

The owner publishes releases **by hand**. Publishing a GitHub Release is the only thing that creates versioned images.

```mermaid
flowchart LR
    A["Bump versions<br/>and changelog"] --> B["Merge to main"]
    B --> C["main builds :edge images"]
    C --> D["Publish release vX.Y.Z"]
    D --> E["version-check"]
    E --> F["Multi-arch images X.Y.Z, X.Y, latest"]
    F --> G["compose.yaml and env.example attached"]
```

| Page | Covers |
|---|---|
| [Versioning](versioning.md) | Where versions live, why they must match the tag, `0.1.0` |
| [Publishing a release](publishing.md) | The exact steps, UI and `gh` |
| [Edge images](edge.md) | `:edge` from `main` for testing |
| [Docs site](docs-site.md) | GitHub Pages setup and how the site publishes |

Version **0.1.0** is the first release.
