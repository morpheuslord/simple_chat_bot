# Testing

## Run the gates

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy core api worker
uv run pytest
```

Pytest runs with `asyncio_mode = auto`. Test paths: `core/tests`, `api/tests`, `worker/tests`.

## Infrastructure

Tests use real Postgres and Redis from `deploy/compose.dev.yaml`.

```bash
docker compose -f deploy/compose.dev.yaml up -d
TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test \
TEST_REDIS_URL=redis://localhost:56379/15 \
uv run pytest
```

When several people or agents test at once against the same servers, each takes its **own database and Redis index**:

| Run | `TEST_DATABASE_URL` database | `TEST_REDIS_URL` db |
|---|---|---|
| Foundation | `scb_test_w1` | 1 |
| Ingestion | `scb_test_w3` | 3 |
| Gateway | `scb_test_w5` | 5 |
| Pipeline | `scb_test_w6` | 6 |
| Admin | `scb_test_w7` | 7 |
| CI and merged | `scb_test` | 15 |

## Shared fixtures

Provided by `scb_core.testing`, a pytest plugin loaded from the root `conftest.py`:

| Fixture | What it gives you |
|---|---|
| `settings` | `AppSettings` for tests |
| `clock` | A `FrozenClock` you advance with `.advance(seconds)` |
| `database` | Creates the database if missing, migrates once per session, truncates every table per test |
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

Auth, CSRF, TOTP, review queue. Playwright for key flows. Widget end to end on an allowed and a disallowed test page.

## No real model calls

`pydantic_ai.models.ALLOW_MODEL_REQUESTS = False` in tests. Agents run against Pydantic AI's `TestModel` and `FunctionModel`. Embeddings use `TestEmbeddingModel`, or the real local model where similarity matters.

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
