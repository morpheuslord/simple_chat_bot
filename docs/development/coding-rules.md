# Coding rules

## Design

- **Object-oriented, properly abstracted.** Classes with one clear responsibility, dependencies injected through constructors, no loose helper modules.
- **Extend, do not duplicate.** Reuse and enhance existing classes and methods to meet new requirements instead of adding parallel helpers.
- **Understand cause and effect** before writing code. Read the neighbouring code, the contract and the spec first.
- **Pydantic v2** for every data model. `pydantic-settings` for configuration.
- **Pydantic AI** for every model interaction. Pin fast-moving dependencies (Pydantic AI, Docling) to exact versions.
- **Async everywhere on request paths**: FastAPI, SQLAlchemy 2 async with asyncpg, `redis.asyncio`, `httpx.AsyncClient`.

```mermaid
flowchart LR
    R["Route"] --> S["Service class"]
    S --> REPO["Repository class"]
    S --> CL["Clock"]
    REPO --> DB["Database"]
    S -. "injected through constructor" .-> CL
```

## Safety rules

- Time comes from `scb_core.clock.Clock`. Never call `datetime.now()` directly.
- Randomness for tokens and IDs only from `secrets`.
- Never log tokens, keys, secrets or full request bodies.
- Visitor messages live only in the `requests` table, never in app logs.
- Secrets come only from the environment. Never from the database, an image or the repository.
- Permitted in a browser: nothing secret. Ever.

## Comments and docstrings

Short, plain, human. Say *why*, not what the next line does.

```python
# Good
# Ban the whole /64, because one home can hold billions of IPv6 addresses.

# Bad
# This function takes an address and returns the network.
```

## Tests

Every change ships with tests for good, bad, expected-error, unexpected, absurd and hostile inputs. See [Testing](testing.md).

## Gates

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy <package>/src <package>/tests
uv run pytest <your tests>
```

Ruff rules in use: `E`, `F`, `W`, `I`, `B`, `UP`, `S`, `ASYNC`, `RUF` (assertions allowed in tests). Mypy runs `strict` with the Pydantic plugin. Line length is 100.

## Commits

- Small and frequent.
- Conventional messages: `feat:`, `fix:`, `test:`, `chore:`, `docs:`.
- **Single author.** No `Co-Authored-By` lines and no AI attribution in commits or pull request bodies.
- Do not push from automation. The owner pushes.

## Documentation

Docs are part of the change. If you change behaviour a page describes, edit the page in the same commit. Keep the writing plain. Diagrams are Mermaid, in fenced `mermaid` blocks, so they diff as text.
