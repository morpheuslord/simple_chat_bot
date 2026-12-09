# Writing good knowledge for a sales bot

The bot is a technical salesperson. It explains what you sell, how it works and how it keeps customers secure, then nudges the visitor to a next step. It can only be as good as what it reads.

```mermaid
flowchart LR
    Q["Visitor question"] --> RET["Retrieval"]
    RET --> P["Best 6 passages"]
    P --> A["Answer"]
    A --> CHK["Grounding check"]
    K["Your writing"] -.->|"decides quality of"| P
```

## Principles

1. **One topic per section, with a clear heading.** Headings travel with each chunk as context, and retrieval uses them.
2. **Answer the question in the first sentence.** The bot paraphrases closely. Start with the fact.
3. **Put the number in the sentence.** The grounding check requires every number, price, version, date and product name in an answer to appear in a cited passage. "Plans start at $29 per user per month" is checkable. "Affordable plans" is not.
4. **Name things the way visitors do.** If people say "SSO", write "single sign-on (SSO)".
5. **Write FAQs for real questions.** Take them from the [Requests](../dashboard/requests.md) page: the `not_in_knowledge` rows are your to-do list.
6. **State what you do not do.** "We do not offer an on-premise version" is a fact. Without it, the bot can only say it does not know.
7. **Keep security content honest and general.** Describe your controls (encryption, audits, access control). Never describe weaknesses or internal systems.
8. **Include the next step.** Where to book a demo, who to contact. The CTA links in the bot's config use this.

## Structure that works

```text
# Product: Acme Gateway

## What it does
Acme Gateway is ... (two sentences)

## How it works
1. ...
2. ...

## Security
Data is encrypted in transit with TLS 1.3 and at rest with AES-256.
We are SOC 2 Type II audited. (date)

## Pricing
Plans start at $29 per user per month. Annual billing saves 15%.

## FAQ
### Do you support SSO?
Yes. SAML and OIDC are supported on the Business plan.
```

## What to avoid

| Avoid | Why |
|---|---|
| Walls of text with no headings | Chunks lose context |
| Marketing fog ("best-in-class") | Nothing for the bot to cite |
| Internal docs, runbooks, tickets | Likely to contain secrets, hostnames and weaknesses |
| Duplicate or contradictory pages | The bot may cite either, or the judge may flag it |
| Outdated pricing | The bot will quote it confidently |
| Screenshots of consoles | Reveal internals. See [OCR and images](ocr-and-images.md) |

## Handling restricted topics

For things the bot must not discuss (unreleased products, negotiated pricing, specific customer names), do both:

- **Do not upload** documents about them.
- **Add them** to the bot's restricted topics so a question about them is deflected rather than answered "I don't know".

## Deflect, never deny

Write your deflection message so it never claims something false. "That's not something I can go into here, but our team at security@acme.com can help." is safe. "We have no vulnerabilities." is not.

## Test and iterate

```mermaid
flowchart LR
    A["Write"] --> B["Ingest"]
    B --> C["Test a question"]
    C --> D{"Right passage?"}
    D -->|no| E["Rewrite heading or add FAQ"]
    E --> B
    D -->|yes| F["Playground"]
    F --> G{"Right answer?"}
    G -->|no| E
    G -->|yes| H["Add to test set"]
```

Use **Test a question** first (free), then the [Model playground](../dashboard/playground.md), then save to a [test set](../dashboard/test-sets.md).
