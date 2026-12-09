# Concepts

This section explains *why* the platform behaves the way it does. Read it once and the rest of the documentation will make more sense.

| Page | What it answers |
|---|---|
| [Threat model and security stance](threat-model.md) | What can an attacker do? Why are there no hidden keys and no IP allowlists? |
| [The three layers](three-layers.md) | Source lock, Turnstile bound to a challenge, and session keys |
| [Bots](bots.md) | The unit of identity: persona, origins, models, limits |
| [Knowledge](knowledge.md) | Sources, chunks, images, and the approved/held/excluded states |
| [Single-pass answering](single-pass-answering.md) | Why one model call, with thinking off |
| [Grounding check](grounding-check.md) | How an answer is verified against its sources |
| [Scoring and bans](scoring-and-bans.md) | Event weights, decay, thresholds and escalation |
| [Privacy](privacy.md) | What is stored, for how long, and what is never stored |

## The idea in one diagram

```mermaid
flowchart LR
    subgraph Expensive["Make abuse expensive"]
        L1["Source lock<br/>browser enforced"]
        L2["Human check<br/>Turnstile + server challenge"]
        L3["Short-lived signed session"]
    end
    subgraph Pointless["Make abuse pointless"]
        K["Answers only from the knowledge base"]
        G["Grounding check"]
    end
    subgraph Visible["Make abuse visible"]
        LOG["Every request logged"]
        SC["Scored per address"]
        BAN["Bannable from the dashboard"]
    end
    L1 --> L2 --> L3 --> K --> G
    L3 --> LOG --> SC --> BAN
```

Anything that runs in a visitor's browser is public. So the platform does not try to hide a key. It makes misuse **expensive**, **pointless** and **visible**.
