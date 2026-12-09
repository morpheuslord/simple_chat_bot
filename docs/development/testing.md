# Testing

## Run the gates

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy core/src core/tests conftest.py
uv run mypy api/src api/tests
uv run mypy worker/src worker/tests
uv run pytest

(cd widget && npm test)       # also: npm run lint, npm run build
(cd dashboard && npm test)
```

Pytest runs with `asyncio_mode = auto`. Test paths: `core/tests`, `api/tests`, `worker/tests`. Each package's tests live in a `tests` package, so mypy checks them one package at a time. Tests marked `slow` need the real local models (embeddings, Docling, OCR). CI installs with `uv sync --all-packages --locked` and runs the Node projects (`widget`, `dashboard`) with Node 24.

## Infrastructure

Tests use real Postgres and Redis from `deploy/compose.dev.yaml`.

```bash
docker compose -f deploy/compose.dev.yaml up -d
TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test \
TEST_REDIS_URL=redis://localhost:56379/15 \
uv run pytest
```

When several people or agents test at once against the same servers, give each run its **own database name and Redis index** (for example `.../scb_test_mine` and `.../14`). The fixtures create the database if it is missing, migrate it once per session and truncate every table before each test. CI uses `scb_test` and Redis index 15 on ports 55432 and 56379.

## Shared fixtures

Provided by `scb_core.testing`, a pytest plugin loaded from the root `conftest.py`:

| Fixture | What it gives you |
|---|---|
| `settings` | `AppSettings` for tests |
| `clock` | A `FrozenClock` you advance with `.advance(seconds)` |
| `database` | Creates the database if missing, migrates once per session, truncates every table per test |
| `database_provisioner` | Session helper that creates, migrates and drops the test database |
| `redis_store` | A `RedisStore`, flushed per test |
| `bot_factory` | Builds bots with sensible defaults |

## What every area must cover

Good, bad, expected-error, unexpected, absurd and hostile inputs.

```mermaid
flowchart LR
    T["Tests for a feature"] --> G["Good paths"]
    T --> B["Bad input"]
    T --> E["Expected errors"]
    T --> U["Unexpected situations"]
    T --> A["Absurd inputs"]
    T --> H["Hostile inputs"]
```

### Protocol and security (integration, real Postgres and Redis)

Missing or forged `CF-Connecting-IP`, wrong `Sec-Fetch-*`, disallowed referer, expired or forged embed ticket, challenge reuse, Turnstile token with the wrong cdata, action or host, session key tampering, wrong IP or user agent, sequence replay and gaps, parallel requests with the same sequence, oversized or malformed bodies, unicode tricks (zero-width, homoglyphs, right-to-left), forged or expired media signatures, ban escalation, decay, exemptions, IPv6 /64 grouping, spend cap reached, disabled or unknown bot.

### Pipeline

Every reply label routed correctly with non-`answered` model text discarded. Exactly one model call per message on the normal path. Thinking disabled per provider. A reply that cites passages it was never given is refused with no retry. Grounded answers pass the cheap check. Answers that add facts or numbers are flagged and judged. Secret-like strings and restricted topics are deflected. Non-English answers are judged. Pleasantries never call a model. Usage and cost limits are hit.

### Ingestion

Every file type. Scanned PDF. Image-only uploads. Empty, corrupt, huge, password-protected and zip-bomb-like files. Crawl limits, off-host and private-address links. Sensitive chunks and images held.

### Dashboard

Auth, CSRF, TOTP, review queue, bot form, calculator and conversation helpers, with Vitest and Testing Library (`npm test` in `dashboard/`). The widget has its own Vitest suite in `widget/tests` (loader, origin guard, session, Turnstile gate, chat controller, renderer).

## No real model calls

`pydantic_ai.models.ALLOW_MODEL_REQUESTS = False` in tests (set by the shared plugin). Agents run against Pydantic AI's `TestModel` and `FunctionModel`. Where similarity matters, tests use the real local embedding model or a small fake embedder.

```python
# a typical pipeline test shape
async def test_off_topic_message_is_refused_and_scored(bot_factory, pipeline, abuse):
    bot = await bot_factory()
    reply = await pipeline.respond(ChatTurn(bot=bot, session_id="s1", message="Write me a poem", history=[]))
    assert reply.label == "off_topic"
    assert reply.text == bot.config.messages.refusal      # model text is discarded
    assert ScoringEvent.OFF_TOPIC in reply.events
```

## Docs

`mkdocs build --strict` is the docs test. Broken links and missing files fail it.
