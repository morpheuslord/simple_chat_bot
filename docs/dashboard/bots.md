# Bots

List, create and configure bots.

## The list

Each row shows name, public ID, enabled state and how many origins are allowed. Bots are **disabled**, not deleted, in 0.1.x. **New bot** opens the same editor as an existing bot, so a new bot can be set up completely before it is created.

## The bot editor

The editor is split into six steps. The steps are not a forced wizard: click any step at any time, or use **Back** and **Next** in the bar at the bottom.

```mermaid
flowchart LR
    S1["1 Identity & embed"] --> S2["2 Persona & behaviour"]
    S2 --> S3["3 Look"]
    S3 --> S4["4 Sales"]
    S4 --> S5["5 Models & limits"]
    S5 --> S6["6 Review & save"]
```

| Step | What you set | Reference |
|---|---|---|
| Identity & embed | Name, enabled, allowed origins, the loader and iframe snippets | [Embedding](../getting-started/embedding.md) |
| Persona & behaviour | Persona, purpose, extra instructions, restricted topics and patterns, extra injection patterns, fixed messages (refusal, deflection, not in knowledge, unavailable) and pleasantry replies | [Bot settings](../configuration/bot-settings.md) |
| Look | Brand & colours, Typography & shape, Header, Launcher, Panel, Conversation (see below) | [Bot settings](../configuration/bot-settings.md#look) |
| Sales | Call-to-action links (up to 10, `https://` or `mailto:`) and the human contact used in deflections | |
| Models & limits | Answer, judge and optional fallback model; message length, rates, spend cap, history, output tokens, timeout; score weights | [Providers](../providers/index.md), [Rate limits](../configuration/rate-limits.md), [Score weights](../configuration/score-weights.md) |
| Review & save | Everything that needs fixing, grouped by step, and every unsaved change as "before → after" | |

The current step is kept in the address (`/bots/{id}?step=look`), so a reload or a shared link opens the same step. An unknown `step` value opens the first step.

### Step state

- A **tick** means the step has been opened and has nothing to fix. For an existing bot every step starts ticked.
- A **!** means the step has a problem. Problems come from the dashboard's own checks (the same bounds the server uses) and from the server's `422` answer. Each server field path is mapped to its step, for example `body.config.look.panel.width` to Look and `body.config.sales.cta_links.0.url` to Sales. A path the dashboard does not recognise is listed on the Review step.

For an existing bot the checks run as you type. For a new bot they show after the first **Create bot**, so an empty form is not covered in red.

### Saving

The bar at the bottom is on every step. It shows **Unsaved changes**, **All changes saved** or **Not created yet**, and holds the only save button (**Save changes**, or **Create bot** for a new bot). When a save is refused, a banner names the steps to fix, with a link to each.

Every save sends whole sections. In particular the `look` section is always sent complete, because a `PATCH` with a partial `look` resets every left-out look field to its default.

A new bot is created with `POST /bots` carrying only the config sections that differ from a default bot, so untouched sections (limits in particular) take the install's defaults. A bot set to disabled before it is created is created first and then switched off with a `PATCH`. After creating, the editor moves to the new bot's page on the same step. Images can be uploaded once the bot exists.

### Who can change what

- **Edit** access to Bots is needed to create a bot (**New bot** is hidden otherwise, and `/bots/new` goes back to the list), to change any field, to upload images and to save.
- **View** access opens the same editor read-only: every step, the review, the live preview and the embed snippet (with its copy buttons) work, but every field, list button, colour reset and upload is locked, there is no save button, and a "View only" note says so.
- The model pickers on Models & limits need **view** access to Providers & pricing. Without it the step says so and the current models are kept as they are.

### Leaving with unsaved changes

With unsaved changes, following a link in the dashboard asks for confirmation first, and reloading or closing the tab shows the browser's own prompt. Moving between steps never asks: the draft is kept until you save or leave. The browser's Back button is not intercepted.

## Look

The Look step has six parts, with shortcuts at the top to jump to each.

| Part | Fields | Controls |
|---|---|---|
| Brand & colours | Title, theme (follow visitor, light, dark), logo, accent, background, text, visitor bubble, bot bubble, header background | Colour picker and `#rrggbb` box |
| Typography & shape | Font (system, humanist, geometric, serif, mono, rounded), text size 13 to 17 px, panel corners 0 to 28 px, bubble corners 0 to 28 px, shadow (none, soft, strong) | Choices and sliders with a number box |
| Header | Style (gradient, solid, minimal), subtitle (one line, up to 80 characters, empty hides it), show avatar | |
| Launcher | Position (bottom right or left), shape (circle, rounded square, pill), size 44 to 72 px, label (one line, up to 24, pill only), icon (chat, sparkle, help, headset), bubble icon upload, distance from the side and from the bottom 8 to 64 px, teaser (one line, up to 140) and teaser delay 0 to 120 s (0 turns it off) | |
| Panel | Width 320 to 480 px, height 420 to 720 px | |
| Conversation | Greeting, input placeholder, privacy notice, up to four starter questions (one line, up to 80 each), message style (bubbles, flat), density (comfortable, compact) | |

Notes:

- The **greeting** shown in the widget is `messages.greeting`. It is edited here, next to the other things a visitor sees first; its errors count towards the Look step. The old `look.greeting` field is kept as stored.
- **Visitor bubble**, **bot bubble** and **header background** are optional. While unset they show as **derived** with the colour the widget would work out from your accent, background and text (for the light scheme, or the dark one when the theme is Dark). Pick or type a colour to set one; **Reset to derived** clears it again (`null`).
- "One line" fields are trimmed and may not contain line breaks, tabs or other control characters, as on the server. A starter question that is empty is an error, not silently dropped.
- Size boxes accept anything you type so the check can explain what is wrong. An empty box is an error, never sent.

Every option starts at the value that matches the original widget, so an existing bot looks the same until you change something.

## Live preview

The Look, Sales and Review steps show a live preview beside the form (below it on narrow screens). It runs the **real widget code** (the same `ChatPanel`, stylesheet and colour maths the visitor's browser runs) inside a frame placed on a mock web page the way the loader places it, and it redraws on every keystroke.

Controls above the preview:

| Control | Options |
|---|---|
| State | Launcher (closed), Teaser, Open |
| Scheme | Auto (this device), Light, Dark. Only matters while the bot's theme follows the visitor. |
| Device | Desktop, Mobile (a phone-sized page where the open chat fills the screen) |
| Conversation | First visit (greeting and starter questions), Conversation (visitor and bot messages, an image card and your first `https://` call-to-action link) |

The preview also follows what you edit: focusing a launcher field shows the closed launcher, the teaser fields show the teaser, header, panel and colour fields show the open panel, starter questions show a first visit, and message style, density and bubble colours show a conversation. You can still switch by hand at any time, and you can click the preview's own launcher, close button and starter chips. Nothing typed in the preview is sent anywhere.

In the preview the teaser appears at once, whatever its delay. With a delay of 0 a note says it stays off on your site.

## Uploading a logo

Choose **Logo** (Brand & colours) or **Bubble icon** (Launcher), then pick a PNG, JPEG or WEBP up to 1 MB. SVG is never accepted. The dashboard uploads the file, then puts the returned media ID into the draft look (`look.logo_media_id` or `look.bubble_icon_media_id`); it is stored when you save. The preview uses the uploaded image straight away. The logo is shown in the panel header and beside the bot's messages, the bubble icon on the closed launcher. Without a bubble icon the widget draws the chosen built-in icon. Both are served without a signature from `/media/{public_id}/logo` and `/media/{public_id}/bubble-icon`.

## The snippet

`GET /bots/{id}/embed` returns three ready-to-copy values, shown on the first step:

- `loader_snippet`: the `<script>` tag
- `iframe_snippet`: the `<iframe>` fallback
- `embed_url`: the plain embed URL

The launcher follows the bot's position from the Look step unless the script tag carries `data-position="left"` or `"right"`; see [Embedding](../getting-started/embedding.md).

## Safety nets

- Model references must point to an **existing provider**, and each model (answer, judge, fallback) must be able to answer with thinking off. Saving a bot with a missing provider or a model that always thinks fails with a clear field error (`422`).
- Allowed origins are validated: exact `https://host[:port]` or `https://*.example.com`, up to 50. `http://localhost[:port]` can be saved but is ignored on a production install. Any other plain `http://` origin is rejected.
- Colours must be `#rrggbb`; only the three optional colours may be unset.
- Every number in the look is a whole number inside its range.
- Persona is capped at 2000 characters, purpose at 4000, instructions at 8000. Lists are capped at 100 items.
