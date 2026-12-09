# Build Contract — Source-Locked Chatbot Platform

**Spec:** `docs/superpowers/specs/2026-12-09-source-locked-chatbot-design.md` (read it
first; this contract fixes the names and boundaries every builder shares).

The build runs as parallel workstreams, each on its own branch. A workstream
touches **only the paths it owns** (§3). If you need something another
workstream owns, code against the interface in §5 and leave a note in your
final report — do not edit their files.

## 1. Global rules (apply to every workstream)

- Python 3.12 (`requires-python >=3.12,<3.14`), uv workspace at repo root
  (members `core`, `api`, `worker`). Add dependencies with
  `uv add --package <scb-core|scb-api|scb-worker> <pkg>`; never edit `uv.lock`
  by hand.
- Pydantic v2 for every data model; `pydantic-settings` for configuration;
  Pydantic AI (pinned exact v2 version) for every model interaction.
- Object-oriented, properly abstracted code: classes with one clear
  responsibility, dependency injection through constructors, no loose helper
  modules. Extend existing classes instead of adding parallel helpers.
- Comments and docstrings short, plain, human.
- Async everywhere on request paths (FastAPI, SQLAlchemy 2 async + asyncpg,
  `redis.asyncio`, `httpx.AsyncClient`).
- Time comes from `scb_core.clock.Clock` (injectable) so tests control it.
- Randomness for tokens/IDs only from `secrets`.
- Never log tokens, keys, secrets, or full request bodies. Visitor messages
  are stored only in the `requests` table, never in app logs.
- Tests (pytest, `asyncio_mode=auto`) cover good, bad, expected-error,
  unexpected, absurd, and hostile inputs for everything you build. Real model
  calls are blocked in tests (`pydantic_ai.models.ALLOW_MODEL_REQUESTS = False`).
- Lint/type gates must pass: `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy <your packages>`, `uv run pytest <your tests>`.
- Commits: small and frequent, conventional messages (`feat:`, `fix:`,
  `test:`, `chore:`, `docs:`). **Single author — never add `Co-Authored-By`
  or any AI/Claude attribution line.** Never push.

## 2. Repository layout

```
pyproject.toml            workspace root (tool config: ruff, mypy, pytest)
core/src/scb_core/        shared library: settings, db, crypto, abuse, knowledge, llm, pipeline
api/src/scb_api/          FastAPI apps: public/, admin/, cli.py, static/, templates/
worker/src/scb_worker/    ingestion + scheduled jobs
widget/                   TypeScript (Vite): loader.js + embed widget
dashboard/                React + TypeScript (Vite) + nginx image
deploy/                   compose.yaml, compose.dev.yaml, .env.example, cloudflared/
.github/workflows/        ci.yml, release.yml
docs/
```

## 3. Workstreams and ownership

| ID | Workstream | Model | Wave | Owns |
|---|---|---|---|---|
| W1 | Foundation | opus | 1 | `core/src/scb_core/{settings,clock,redis_store}.py`, `core/src/scb_core/db/**` (all ORM models + Alembic migrations for **every** table in §6), `core/src/scb_core/crypto/**`, `core/src/scb_core/bots/**`, `core/src/scb_core/testing.py`, root `conftest.py`, `.github/workflows/ci.yml` |
| W2 | Widget + loader | sonnet | 1 | `widget/**` |
| W3 | Ingestion | sonnet | 1→2 | `worker/**` (including `worker/Dockerfile`), `core/src/scb_core/screening/**`, `core/src/scb_core/knowledge/embedding.py`, `core/src/scb_core/knowledge/models.py` |
| W4 | Deploy + release | sonnet | 1 | `api/Dockerfile`, `dashboard/Dockerfile`+`dashboard/nginx.conf`, `deploy/compose.yaml`, `deploy/.env.example`, `deploy/cloudflared/**`, `.github/workflows/release.yml`, `.dockerignore`, `README.md`, `docs/operations.md` |
| W5 | Public gateway | opus | 2 | `core/src/scb_core/abuse/**`, `core/src/scb_core/request_log.py`, `api/src/scb_api/public/**`, `api/src/scb_api/security/**`, `api/src/scb_api/templates/**`, `api/src/scb_api/cli.py` |
| W6 | Answer pipeline | opus | 2 | `core/src/scb_core/llm/**`, `core/src/scb_core/pipeline/**`, `core/src/scb_core/knowledge/retrieval.py`, `core/src/scb_core/knowledge/images.py` |
| W7 | Admin API + dashboard | sonnet | 2 | `api/src/scb_api/admin/**`, `dashboard/**` (except Dockerfile/nginx.conf) |

Each workstream's tests live beside its package (`core/tests/<area>/`,
`api/tests/<area>/`, `worker/tests/`).

## 4. Settings (`scb_core.settings.AppSettings`, env vars, no prefix)

| Env var | Type | Notes |
|---|---|---|
| `ENVIRONMENT` | `production`\|`development`\|`test` | default `production`; debug/docs only outside production |
| `DATABASE_URL` | str | `postgresql+asyncpg://…` |
| `REDIS_URL` | str | `redis://…` |
| `APP_MASTER_KEY` | SecretStr | base64 of 32 random bytes; required; sub-keys derived with HKDF-SHA256 per purpose label |
| `CHAT_DOMAIN` | str | e.g. `chat.example.com` (host only) |
| `TURNSTILE_SITE_KEY` | str | public |
| `TURNSTILE_SECRET_KEY` | SecretStr | |
| `RETENTION_DAYS` | int | default 30 |
| `MEDIA_DIR` | path | default `/data/media` |
| `ADMIN_BOOTSTRAP_EMAIL` / `ADMIN_BOOTSTRAP_PASSWORD` | optional | first admin only |
| `CF_ACCESS_TEAM_DOMAIN` / `CF_ACCESS_AUD` | optional | dashboard behind Cloudflare Access |
| `DASHBOARD_BIND` | str | compose only, default `127.0.0.1` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | optional | tracing |

Secrets come only from the environment (never from the DB, image, or repo).
The dashboard shows whether they are set, never their values.

## 5. Shared interfaces (exact names)

```python
# scb_core.clock
class Clock:
    def now(self) -> datetime: ...          # timezone-aware UTC
class FrozenClock(Clock): ...               # tests: .advance(seconds)

# scb_core.settings
class AppSettings(BaseSettings): ...        # §4
def get_settings() -> AppSettings: ...      # cached

# scb_core.db
class Database:                              # owns engine + async_sessionmaker
    def __init__(self, url: str) -> None: ...
    def session(self) -> AsyncContextManager[AsyncSession]: ...
    async def dispose(self) -> None: ...
class Base(DeclarativeBase): ...             # all ORM models in scb_core.db.models

# scb_core.redis_store
class RedisStore:                            # wraps redis.asyncio.Redis, key prefixing "scb:"
    def __init__(self, url: str) -> None: ...
    @property
    def client(self) -> Redis: ...
    def key(self, *parts: str) -> str: ...

# scb_core.crypto
class KeyDerivation:                         # HKDF-SHA256 from APP_MASTER_KEY
    def derive(self, label: str, length: int = 32) -> bytes: ...
class SecretBox:                             # AES-256-GCM, for secrets stored in Postgres
    def seal(self, plaintext: bytes) -> bytes: ...
    def open(self, sealed: bytes) -> bytes: ...
class TokenAudience(StrEnum): EMBED = "embed"; SESSION = "session"; MEDIA = "media"
class SignedTokenCodec:                      # "v1.<kid>.<b64url payload>.<b64url hmac-sha256>"
    async def issue(self, audience: TokenAudience, claims: BaseModel, ttl: timedelta) -> str: ...
    async def verify[T: BaseModel](self, token: str, audience: TokenAudience, model: type[T]) -> T: ...
    # raises TokenInvalid (bad format/signature/audience/kid) or TokenExpired; max token length 2048
class SigningKeyRing:                        # keys in `signing_keys`, sealed by SecretBox,
    async def current(self) -> SigningKey: ...   # rotates lazily every 24h (pg advisory lock)
    async def get(self, kid: str) -> SigningKey | None: ...  # valid for verify 24h + 1h after retirement

# scb_core.bots
class BotLook(BaseModel): ...                # title, logo_media_id, bubble_position, colors, greeting,
                                             # placeholder, privacy_notice, theme
class BotLimits(BaseModel):                  # defaults from spec
    max_message_chars: int = 500; messages_per_session: int = 10
    bot_messages_per_minute: int = 60; daily_spend_cap_usd: Decimal = Decimal("2.00")
    history_turns: int = 4; max_output_tokens: int = 400; answer_timeout_s: int = 15
class BotSales(BaseModel): cta_links: list[CtaLink]; contact: str
class BotModels(BaseModel): answer: ModelRef; judge: ModelRef; fallback: ModelRef | None
class ModelRef(BaseModel): provider_id: UUID; model_name: str
class BotMessages(BaseModel): greeting, refusal, deflection, not_in_knowledge, unavailable: str
                              pleasantry_replies: dict[str, str]
class BotConfig(BaseModel): persona: str; purpose: str; instructions: str;
                            restricted_topics: list[str]; restricted_patterns: list[str];
                            look: BotLook; limits: BotLimits; sales: BotSales;
                            models: BotModels | None; messages: BotMessages;
                            score_weights: dict[str, int]; extra_injection_patterns: list[str]
class BotView(BaseModel): id: UUID; public_id: str; name: str; enabled: bool;
                          allowed_origins: list[str]; config: BotConfig
class BotRepository:
    async def get_public(self, public_id: str) -> BotView | None: ...   # enabled or not
    async def get(self, bot_id: UUID) -> BotView | None: ...
    async def list(self) -> list[BotView]: ...
    async def create(self, name: str, allowed_origins: list[str], config: BotConfig) -> BotView: ...
    async def update(self, bot_id: UUID, **changes) -> BotView: ...
class OriginPolicy:                          # exact https origins + "https://*.example.com"
    def __init__(self, allowed: list[str], allow_http_localhost: bool = False) -> None: ...
    def allows(self, origin: str | None) -> bool: ...
    def frame_ancestors(self) -> str: ...

# scb_core.knowledge (W3 owns models.py + embedding.py)
class KnowledgeEmbedder:                     # Pydantic AI Embedder, sentence-transformers BAAI/bge-small-en-v1.5, dim 384
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...
# scb_core.screening (W3)
class SensitivityScanner:
    def scan(self, text: str, extra_patterns: list[str] = []) -> ScreenResult: ...  # ScreenResult(flagged: bool, reasons: list[str])

# scb_core.abuse (W5)
class ScoringEvent(StrEnum): OFF_TOPIC, SENSITIVE, NOT_IN_KNOWLEDGE, RATE_LIMITED,
    FAILED_VERIFICATION, HEADER_MISMATCH, PROTOCOL_VIOLATION, ABUSIVE, INJECTION, TAMPERING
class ClientIdentity(BaseModel): ip: str; network: str; ip_hash: str; ua_hash: str; country: str | None
class BanService: ...   # check / impose_temporary / impose_manual / lift / confirm_permanent / rebuild_mirror
class ExemptionList: ...
class AbuseGuard:
    async def record(self, event: ScoringEvent, identity: ClientIdentity, bot: BotView | None) -> GuardOutcome: ...

# scb_core.pipeline (W6)
class ChatTurn(BaseModel): bot: BotView; session_id: str | None; message: str;
                           history: list[ModelMessage]; test_overrides: StageOverrides | None
class ChatReply(BaseModel): text: str; label: ReplyLabel; image_ids: list[UUID];
                            events: list[ScoringEvent]; usage: list[StageUsageRecord];
                            trace: PipelineTrace | None   # full detail only in test mode
class Responder(Protocol):
    async def respond(self, turn: ChatTurn) -> ChatReply: ...
class AnswerPipeline(Responder): ...         # spec §8; single pass by default
class CostCalculator: ...                    # spec §12.4, pure computation over prices + averages
```

`ReplyLabel` values: `pleasantry`, `answered`, `not_in_knowledge`, `off_topic`,
`sensitive`, `injection`, `abusive`, `unavailable`.

## 6. Database tables (W1 creates all of them in the first migration)

UUID primary keys (`uuid4`) unless stated; `created_at`/`updated_at`
timestamptz on every table.

- `admins` (email unique, password_hash, totp_secret sealed bytea null, is_active)
- `admin_sessions` (admin_id, token_hash unique, expires_at, ip, user_agent)
- `providers` (name, kind: openai|anthropic|google|groq|mistral|openrouter|bedrock|ollama|openai_compatible, base_url null, credentials sealed bytea, enabled)
- `model_prices` (provider_kind, model_name, input_per_mtok, output_per_mtok, cache_read_per_mtok, cache_write_per_mtok — numeric(12,6); unique(provider_kind, model_name); source: default|manual)
- `bots` (public_id unique, name, enabled, allowed_origins text[], config jsonb)
- `media` (bot_id null, kind: logo|bubble_icon|knowledge_image, path, mime, bytes, sha256)
- `knowledge_sources` (bot_id, kind: url|crawl|file, origin text, filename null, settings jsonb, status: queued|converting|ocr|screening|embedding|ready|needs_review|failed, error null, last_ingested_at)
- `knowledge_chunks` (bot_id, source_id, ordinal, text, headings text[], location jsonb, state: approved|held|excluded, screen_reasons text[], tsv tsvector generated from text, embedding vector(384)); HNSW index on embedding (cosine), GIN on tsv
- `knowledge_images` (bot_id, source_id, media_id, caption null, ocr_text null, location jsonb, state, screen_reasons text[])
- `chunk_images` (chunk_id, image_id) PK both
- `bot_topic_summaries` (bot_id unique, summary text)
- `requests` (bigserial id, at, bot_id null, session_id null, ip inet null, ip_hash, country null, kind: chat|security, label null, event null, message null, reply null, outcome, score_delta int, details jsonb)
- `stage_usage` (bigserial id, request_id null fk, test_run_result_id null fk, bot_id, stage: answer|judge|embed_query, provider_kind, model_name, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, model_requests, tool_calls, cost_usd numeric(12,6), latency_ms, is_test bool)
- `test_sets` (bot_id, name), `test_cases` (test_set_id, question, history jsonb, expected_label, must_mention text[], must_not_mention text[])
- `test_runs` (test_set_id null, bot_id, overrides jsonb, started_by admin_id, status, totals jsonb)
- `test_run_results` (test_run_id, test_case_id null, question, reply, label, passed bool null, trace jsonb)
- `bans` (network cidr, ip_hash null, scope: install|bot, bot_id null, kind: temporary|manual|permanent, reason, starts_at, ends_at null, created_by admin_id null, flagged_for_permanent bool, evidence_request_ids bigint[], lifted_at null)
- `ip_exemptions` (network cidr unique, note, created_by)
- `settings` (key text PK, value jsonb) — e.g. `gateway_policy`, `answer_mode`, `test_spend_cap_usd`
- `signing_keys` (kid text PK, secret sealed bytea, created_at, retired_at null)

## 7. Public HTTP contract (W5 serves it, W2 consumes it)

All JSON, `Content-Type: application/json`. Errors:
`{"error": "reverify"|"slow_down"|"blocked"|"unavailable"|"bad_request", "request_id": str}`
with status 401 / 429 (+`Retry-After`) / 403 / 503 / 400.

- `GET /loader.js` — static. Host tag: `<script src="https://CHAT_DOMAIN/loader.js" data-bot="<public_id>" async></script>`.
- `GET /embed/{public_id}[?mode=bubble|panel]` — HTML. The loader opens it with
  `mode=bubble` (iframe starts bubble-sized and asks the parent to resize when
  opened); a plain `<iframe>` embed omits it and gets `panel` (chat fills the
  iframe). Data for the widget in
  `<script type="application/json" id="scb-config">{…}</script>`:
  `{"bot_id","ticket","allowed_origins":[…],"turnstile_site_key","look":{…},"messages":{"greeting","privacy_notice"},"max_message_chars"}`.
  Widget JS/CSS at `/static/widget/widget.js` and `/static/widget/widget.css`.
- `POST /v1/session/challenge` `{"ticket": str}` → `{"challenge_id": str, "nonce": str, "action": "chat"}`
- `POST /v1/session/verify` `{"challenge_id": str, "turnstile_token": str}` →
  `{"session_key": str, "expires_in": int, "messages_left": int}`
- `POST /v1/chat` headers `Authorization: Bearer <session_key>`, `X-Seq: <int, starts at 1>`,
  body `{"message": str}` →
  `{"reply": str, "label": ReplyLabel, "images": [{"url": str, "caption": str|null}], "messages_left": int, "notice": "warning"|null}`
- `GET /v1/media/{image_id}?sig=<media token>` — image bytes.
- Loader ↔ iframe `postMessage` (exact origins only):
  iframe → parent `{"type":"scb:open"|"scb:close"|"scb:resize","height"?:int}`;
  parent → iframe `{"type":"scb:toggle"}`.

## 8. Process entrypoints (W4 wires them into images)

- `scb-api serve public --host 0.0.0.0 --port 8080`
- `scb-api serve admin --host 0.0.0.0 --port 8081`
- `scb-api migrate` (Alembic upgrade head, then exit)
- `scb-api healthcheck --port <p>` (exit 0/1)
- `scb-api bots create --name … --origin …` (prints public_id)
- `scb-worker run` (job consumer + scheduler)
- `scb-worker download-models` (build time: fetch Docling, OCR, and embedding
  models into the image so runtime is offline)
- Widget build output copied into the api image at
  `api/src/scb_api/static/widget/` (`widget.js`, `widget.css`) and
  `api/src/scb_api/static/loader.js`.

## 9. Test infrastructure (W1)

`deploy/compose.dev.yaml` (already in the base commit) runs
`pgvector/pgvector:pg17` on `127.0.0.1:55432` (user/password `scb`/`scb`) and
`redis:8-alpine` on `127.0.0.1:56379`. Start it with
`docker compose -f deploy/compose.dev.yaml up -d` if it is not running.

Workstreams run tests **at the same time against the same servers**, so each
uses its own database and Redis DB index:

| Workstream | `TEST_DATABASE_URL` database | `TEST_REDIS_URL` db |
|---|---|---|
| W1 | `scb_test_w1` | 1 |
| W3 | `scb_test_w3` | 3 |
| W5 | `scb_test_w5` | 5 |
| W6 | `scb_test_w6` | 6 |
| W7 | `scb_test_w7` | 7 |
| CI / merged | `scb_test` | 15 |

Example: `TEST_DATABASE_URL=postgresql+asyncpg://scb:scb@localhost:55432/scb_test_w5 TEST_REDIS_URL=redis://localhost:56379/5 uv run pytest api/tests`.

Shared fixtures live in `scb_core.testing` (a pytest plugin loaded from the
root `conftest.py` via `pytest_plugins = ["scb_core.testing"]`):
`settings`, `clock` (FrozenClock), `database` (creates the database if
missing, migrates once per session, truncates all tables per test),
`redis_store` (flushes its DB index per test), `bot_factory`.
