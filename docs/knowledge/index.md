# Knowledge guide

How to get good, safe knowledge into a bot.

```mermaid
flowchart LR
    A["Choose sources"] --> B["Clean them up"]
    B --> C["Ingest"]
    C --> D["Review held items"]
    D --> E["Test questions"]
    E -->|"gaps"| B
    E -->|"good"| F["Go live"]
```

| Page | Covers |
|---|---|
| [Supported formats](formats.md) | File types, limits, what is extracted |
| [OCR and images](ocr-and-images.md) | Scanned documents, figures, image-only uploads |
| [Screening and review queue](screening.md) | Sensitivity screening and approving held items |
| [Web crawler](crawler.md) | Single URL and crawl limits and safety |
| [Writing good knowledge](writing-knowledge.md) | How to write for a sales bot |

## The golden rule

**The bot can only say what you let it read.** Every answer must cite passages. If a fact is not in an approved passage, the bot says it does not have that information and points to a human.

This is a feature. It also means the quality of the bot is the quality of its knowledge.
