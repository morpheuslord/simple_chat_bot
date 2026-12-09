# First bot

## 1. Create it

**Bots**, **New bot**. Provide:

| Field | Example |
|---|---|
| Name | `Acme sales assistant` |
| Allowed origins | `https://www.acme.com` (and `https://*.acme.com` if you need subdomains) |

Defaults for everything else are filled in. You can also create one from the command line:

```bash
docker compose -p scb exec api-admin scb-api bots create --name "Acme sales assistant" --origin https://www.acme.com
```

It prints the **public ID** (`b_...`).

## 2. Describe it

On the bot page set:

- **Persona**: "A knowledgeable, friendly technical salesperson for Acme."
- **Purpose**: what Acme sells and which topics the bot covers.
- **Sales**: CTA links (`Book a demo`, `Contact sales`) and a contact (`sales@acme.com`).
- **Restricted topics**: anything the bot must deflect, for example unreleased products.
- **Messages**: refusal, deflection and not-in-knowledge messages in your voice. Remember: deflect, never deny.
- **Look**: title, logo (PNG, JPEG or WEBP up to 1 MB), colours, greeting, input placeholder, privacy notice.

## 3. Choose models and limits

- **Models**: pick the answer model and the judge model. They can be the same cheap model. Add a fallback if you want one.
- **Limits**: start with the defaults (500 characters, 10 messages per session, 60 messages per minute per bot, 2.00 USD per day, 4 history turns, 400 output tokens, 15 s timeout) and adjust after you see real traffic.

A model that cannot turn thinking off (for example `gpt-5` or a Gemini 2.5 model) is refused when you save the bot.

## 4. Add knowledge

**Knowledge**, then upload files, add a URL or start a crawl. Watch the status move to `ready` or `needs_review`. Then open the **review queue** and approve or exclude held items. Every image is held until you approve it.

See the [Knowledge guide](../knowledge/index.md).

## 5. Test before anyone sees it

Use the **test-a-question** box on the Knowledge page to see what would be retrieved. Then open the [Model playground](../dashboard/playground.md), choose the bot and ask real questions. Check:

- The label is right (`answered`, `not_in_knowledge`, `off_topic`, ...).
- Cited passages actually support the answer.
- The cost per message is where you want it.

Save the good questions as a [test set](../dashboard/test-sets.md) so you can re-run them after any change.

## 6. Copy the snippet

The bot page shows the **loader snippet** and the **iframe snippet**. Continue to [Embedding on your site](embedding.md).
