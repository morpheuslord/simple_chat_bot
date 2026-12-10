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
| `diagrams` | bool | Default `true`. Answers may include one small Mermaid diagram (flowchart, sequence or state diagram) built only from the knowledge passages, which the chat widget draws. `false` drops the diagram rules from the answer prompt and makes the widget show any ```` ```mermaid ```` block as plain text. Strictly boolean. In the dashboard: Persona & behaviour, "Diagrams in answers". See [Diagrams in answers](../concepts/single-pass-answering.md#diagrams-in-answers). |
| `restricted_topics` | list of strings | Plain-language topics to deflect. Max 100 items. |
| `restricted_patterns` | list of strings | Regular expressions (max 200 characters each) to deflect. Screening and the reply check use them. |
| `extra_injection_patterns` | list of strings | Added to the built-in manipulation rules |

## Look

Every look field has a default, and the defaults draw the widget exactly as it looked before the option existed. A bot saved without the newer keys keeps its look. Unknown keys are rejected.

| Field | Type | Default / notes |
|---|---|---|
| `title` | string | Shown in the panel header |
| `logo_media_id` | UUID or null | Uploaded via the dashboard (PNG, JPEG, WEBP, max 1 MB) |
| `bubble_icon_media_id` | UUID or null | Optional separate bubble icon. Wins over `launcher.icon`. |
| `bubble_position` | `bottom-right` or `bottom-left` | `bottom-right`. The loader follows it unless the script tag sets `data-position`. |
| `colors.accent`, `colors.background`, `colors.text` | `#rrggbb` | `#2563EB`, `#FFFFFF`, `#111827` |
| `colors.user_bubble`, `colors.bot_bubble`, `colors.header_background` | `#rrggbb` or null | `null` means derived: the visitor's bubbles use the accent, the bot's a light shade of the text colour, the header a wash of the accent. Text on every one of them is kept at 4.5:1 contrast. |
| `greeting` | string | First message in the widget |
| `placeholder` | string | Input placeholder |
| `privacy_notice` | string | Shown under the input |
| `theme` | `light`, `dark` or `auto` | |
| `typography.font` | `system`, `humanist`, `geometric`, `serif`, `mono`, `rounded` | `system`. Each is a stack of fonts already installed on the visitor's device; no web font is downloaded. |
| `typography.size` | integer 13 to 17 | `15` (px), the size of message and input text |
| `shape.panel_radius` | integer 0 to 28 | `20` (px) |
| `shape.bubble_radius` | integer 0 to 28 | `18` (px). Also rounds the input, starter questions and image cards. |
| `shape.message_style` | `bubbles` or `flat` | `bubbles`. `flat` drops the bot's bubble so replies read as plain text; the visitor's messages keep theirs. |
| `shape.density` | `compact` or `comfortable` | `comfortable` |
| `shape.shadow` | `none`, `soft` or `strong` | `soft` |
| `panel.width` | integer 320 to 480 | `380` (px) |
| `panel.height` | integer 420 to 720 | `588` (px). Shrinks to fit short windows. |
| `panel.offset_x`, `panel.offset_y` | integer 8 to 64 | `24` (px) from the screen edge to the launcher, which the panel lines up with |
| `header.style` | `solid`, `gradient` or `minimal` | `gradient`. `minimal` uses the panel background. |
| `header.subtitle` | one line, max 80 characters | `Usually replies instantly`. Empty hides it. |
| `header.show_avatar` | bool | `true`. Hides the logo or initials in the header only. |
| `launcher.shape` | `circle`, `rounded-square` or `pill` | `circle` |
| `launcher.size` | integer 44 to 72 | `56` (px) |
| `launcher.label` | one line, max 24 characters | Empty. Shown beside the icon on the `pill` shape only. |
| `launcher.icon` | `chat`, `sparkle`, `help`, `headset` | `chat`. Used when no bubble icon is uploaded. |
| `launcher.teaser` | one line, max 140 characters | Empty. A note that pops up beside the closed launcher. |
| `launcher.teaser_delay_s` | integer 0 to 120 | `0`, which turns the teaser off. Once a visitor dismisses the teaser or opens the chat, it stays away for the rest of the visit. |
| `starter_questions` | list of up to 4 lines, 1 to 80 characters each | Empty. Shown as buttons under the greeting until the visitor's first message. A click sends the question as the visitor's own message, through every normal check. |

"One line" text is trimmed and may not contain line breaks or control characters.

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

## Answer cache

`cache` lets a repeated first question be answered without calling the model. See [Answer cache](../flows/answer-pipeline.md#answer-cache). In the dashboard: Models & limits, "Answer cache".

| Field | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Strictly boolean. Off: the cache is never read or written. |
| `similarity_threshold` | 0.95 | Cosine similarity a reworded question needs to reuse an answer (0.85 to 0.99). Exact matches after normalising always count. |
| `ttl_hours` | 168 | How long an entry lives (1 to 720). Never longer than `RETENTION_DAYS`, because entries keep the question text. |
| `max_entries` | 500 | Entries kept per bot (10 to 1000); the oldest go first. |

Saving the bot, or any knowledge change (ingestion finished, source deleted, review decision), starts a fresh cache. Changing only the `cache` section keeps the entries.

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
