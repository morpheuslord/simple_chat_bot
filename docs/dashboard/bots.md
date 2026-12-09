# Bots

List, create and configure bots.

## The list

Each row shows name, public ID, enabled state, allowed origins, and today's spend. Bots are **disabled**, not deleted, in 0.1.0.

## The bot page

```mermaid
flowchart LR
    T1["Identity"] --> T2["Look"]
    T2 --> T3["Sales"]
    T3 --> T4["Restricted topics"]
    T4 --> T5["Messages"]
    T5 --> T6["Models"]
    T6 --> T7["Limits"]
    T7 --> T8["Scoring"]
    T8 --> T9["Embed"]
```

| Section | What you set | Reference |
|---|---|---|
| Identity | Name, enabled, persona, purpose, instructions, allowed origins | [Bot settings](../configuration/bot-settings.md) |
| Look | Title, logo, bubble icon, position, colours, greeting, placeholder, privacy notice, theme | |
| Sales | CTA links and contact | |
| Restricted topics | Topics and patterns to deflect, extra injection patterns | |
| Messages | Refusal, deflection, not in knowledge, unavailable, pleasantry replies | |
| Models | Answer, judge and optional fallback | [Providers](../providers/index.md) |
| Limits | Message length, budget, rates, spend cap, history, output tokens, timeout | [Rate limits](../configuration/rate-limits.md) |
| Scoring | Event weights | [Score weights](../configuration/score-weights.md) |
| Embed | Loader snippet, iframe snippet, embed URL | [Embedding](../getting-started/embedding.md) |

## Live preview

A preview of the widget with your current look and greeting, so you can check colours and text before saving.

## Uploading a logo

Choose **Logo** or **Bubble icon**, then pick a PNG, JPEG or WEBP up to 1 MB. SVG is never accepted. The dashboard uploads the file, then saves the returned media ID into the bot's look (`look.logo_media_id` or `look.bubble_icon_media_id`). The logo is shown in the panel header and the bubble icon on the closed chat bubble. Without a bubble icon the widget draws its default icon. Both are served without a signature from `/media/{public_id}/logo` and `/media/{public_id}/bubble-icon`.

## The snippet

`GET /bots/{id}/embed` returns three ready-to-copy values:

- `loader_snippet`: the `<script>` tag
- `iframe_snippet`: the `<iframe>` fallback
- `embed_url`: the plain embed URL

## Safety nets

- Model references must point to an **existing provider**, and each model (answer, judge, fallback) must be able to answer with thinking off. Saving a bot with a missing provider or a model that always thinks fails with a clear field error (`422`).
- Allowed origins are validated: exact `https://host[:port]` or `https://*.example.com`. `http://localhost[:port]` can be saved but is ignored on a production install. Any other plain `http://` origin is rejected.
- Colours must be `#rrggbb`.
- Instructions are capped at 8000 characters. Lists are capped at 100 items.
