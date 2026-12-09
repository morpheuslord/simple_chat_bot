# Development

For people changing the code.

```mermaid
flowchart LR
    A["Clone"] --> B["Start dev services"]
    B --> C["uv sync"]
    C --> D["Write test first"]
    D --> E["Implement"]
    E --> F["ruff, mypy, pytest"]
    F --> G["Small commit"]
```

| Page | Covers |
|---|---|
| [Repository layout](repo-layout.md) | Directories, packages and who owns what |
| [Local development](local-dev.md) | Dev services, running the apps, the dashboard and widget |
| [Testing](testing.md) | Test infrastructure, fixtures, what every area must cover |
| [Coding rules](coding-rules.md) | Style, abstraction, comments, commits |
| [Adding a provider](adding-a-provider.md) | A new model provider end to end |
| [Adding a file type](adding-a-file-type.md) | A new knowledge format end to end |

## Stack

| Layer | Choice |
|---|---|
| Language | Python 3.12 (`>=3.12,<3.14`), TypeScript |
| Package manager | uv workspace (`core`, `api`, `worker`) |
| Web | FastAPI, async everywhere on request paths |
| Data | SQLAlchemy 2 async with asyncpg, Alembic, Postgres 17 with pgvector |
| Cache and queue | Redis 8 via `redis.asyncio` |
| Models | Pydantic AI 2.80.0 (pinned exactly, `pydantic-ai-slim` with the provider extras), Pydantic v2, `pydantic-settings` |
| Ingestion | Docling 2.157.0 (pinned exactly), RapidOCR on ONNX Runtime, CPU-only torch from the PyTorch CPU index |
| Embeddings | `sentence-transformers`, `BAAI/bge-small-en-v1.5` |
| HTTP client | `httpx.AsyncClient` |
| Widget | TypeScript with Vite (Node 22 in the image build, Node 24 in CI) |
| Dashboard | React and TypeScript with Vite, served by nginx |
| Lint and types | ruff, mypy (strict, pydantic plugin) |
| Tests | pytest, `asyncio_mode=auto`. Vitest for the widget and dashboard |

## Principles

- Time comes from an injectable `Clock`, so tests control it.
- Randomness for tokens and IDs comes only from `secrets`.
- Never log tokens, keys, secrets or full request bodies. Visitor messages are stored only in the `requests` table.
- Real model calls are blocked in tests.
