# Bot settings

Every setting on a bot, with its default. All are editable in the dashboard on the bot page, and are stored in `bots.config` (JSON) except name, enabled and allowed origins.

```mermaid
flowchart TD
    B["Bot"] --> N["name, enabled, allowed_origins"]
    B --> C["config"]
    C --> P["persona, purpose, instructions"]
    C --> R["restricted_topics, restricted_patterns"]
    C --> L["look"]
    C --> LI["limits"]
    C --> S["sales"]
    C --> M["models"]
    C --> ME["messages"]
    C --> SW["score_weights"]
    C --> X["extra_injection_patterns"]
```

## Identity

| Field | Type | Notes |
|---|---|---|
| `name` | string | Display name in the dashboard |
| `enabled` | bool | Disabled bots serve the neutral unavailable page |
| `allowed_origins` | list of strings | Exact `https://host[:port]` or `https://*.example.com` (the wildcard matches subdomains, never the bare domain). At most 50. `http://localhost[:port]` can be saved but is only honoured when `ENVIRONMENT` is not `production`. Other plain-http origins are rejected. |
| `persona` | string | Who the bot is. Max 2000 characters. |
| `purpose` | string | What it is for. Max 4000 characters. |
| `instructions` | string | Extra guidance. Max 8000 characters. |
| `restricted_topics` | list of strings | Plain-language topics to deflect. Max 100 items. |
| `restricted_patterns` | list of strings | Regular expressions (max 200 characters each) to deflect. Screening and the reply check use them. |
| `extra_injection_patterns` | list of strings | Added to the built-in manipulation rules |

## Look

| Field | Type | Default / notes |
|---|---|---|
| `title` | string | Shown in the panel header |
| `logo_media_id` | UUID or null | Uploaded via the dashboard (PNG, JPEG, WEBP, max 1 MB) |
| `bubble_icon_media_id` | UUID or null | Optional separate bubble icon |
| `bubble_position` | `bottom-right` or `bottom-left` | |
| `colors.accent`, `colors.background`, `colors.text` | `#rrggbb` | |
| `greeting` | string | First message in the widget |
| `placeholder` | string | Input placeholder |
| `privacy_notice` | string | Shown under the input |
| `theme` | `light`, `dark` or `auto` | |

## Limits

| Field | Default | Meaning |
|---|---|---|
| `max_message_chars` | 500 | Longer messages are refused with `400 bad_request` and a protocol-violation score. Range 1 to 4000. |
| `messages_per_session` | 10 | Then the visitor must re-verify (1 to 1000) |
| `bot_messages_per_minute` | 60 | Global rate across all visitors of this bot |
| `daily_spend_cap_usd` | 2.00 | When reached the bot answers with its `unavailable` message (a `200` reply) until 00:00 UTC |
| `history_turns` | 4 | Turns of conversation passed to the model (0 to 50) |
| `max_output_tokens` | 400 | Output cap per answer call (16 to 16000) |
| `answer_timeout_s` | 15 | Per model call (1 to 120 seconds) |

New bots take their limits from the install-wide defaults in **Settings** (`defaults.limits`).

## Sales

| Field | Notes |
|---|---|
| `cta_links` | List of `{label, url}`. The bot may suggest them. |
| `contact` | Human contact for deflections and not-in-knowledge replies |

## Models

| Field | Notes |
|---|---|
| `models.answer` | `{provider_id, model_name}` for the answer call |
| `models.judge` | `{provider_id, model_name}` for the judge. May equal the answer model. The judge runs only when the grounding check flags an answer. |
| `models.fallback` | Optional fallback model. When set, SDK-level retries are 0 and the fallback runs on failure. |
| `models` itself | May be `null` for a bot with no models yet. Such a bot cannot answer. |

Only models that can run with thinking off can be saved in single-pass mode: the answer, judge and fallback models are checked when the bot is saved, and a model that always thinks is refused with a `422` field error. See [Thinking off](../providers/thinking-off.md).

## Messages

| Field | Used for |
|---|---|
| `greeting` | Widget greeting (also in the embed config) |
| `refusal` | `off_topic`, `injection`, `abusive` |
| `deflection` | `sensitive` |
| `not_in_knowledge` | Nothing grounded to say |
| `unavailable` | Provider failure, spend cap reached |
| `pleasantry_replies` | Map from a pleasantry kind (for example `greeting`, `thanks`, `goodbye`) to a reply. No model call. |

## Scoring

`score_weights` maps event names to points. See [Score weights](score-weights.md). Ban thresholds are install-wide, not per bot, because the score is one per address across all bots.

## Updating

`PATCH /bots/{id}` replaces each config section **whole**. Sending `limits` replaces the entire limits object, so send all of its fields. The dashboard does this for you. The fields persona, purpose, instructions, the topic and pattern lists, and `score_weights` are single values and are replaced as sent.
