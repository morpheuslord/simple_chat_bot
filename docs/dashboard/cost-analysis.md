# Cost analysis

Two tools: **actual spend** (what happened) and the **calculator** (what would happen).

```mermaid
flowchart LR
    U[("stage_usage rows")] --> A["Actual spend"]
    P[("model_prices")] --> A
    U --> TA["Token averages"]
    TR["Test runs"] --> TA
    TA --> C["Calculator"]
    P --> C
    C --> O["Cost per message, conversation, day, month"]
```

## Actual spend

Group by **bot**, **day**, **stage**, **model** or **outcome** (`answered`, `refused`, `deflected`, `blocked`). Default range is the last 30 days, maximum 366. Test spend is excluded unless you tick **include tests**.

| Figure | Meaning |
|---|---|
| Total spend | Sum of `cost_usd` in range |
| Cost per answered message | Total spend divided by answered messages |
| Refusal share | Fraction of spend that went on refused messages |
| Abuse share | Fraction of spend that went on abusive or injection traffic |
| Spend vs cap | Today's spend against each bot's daily cap |
| Top costly sessions | The most expensive sessions |
| Unpriced models | Models used with no price row. Their cost shows as 0 |

!!! warning "Price every model"
    A model without a price shows `0` cost and cannot trigger a spend cap. The page lists such models under *unpriced models*. Fix them on [Providers and pricing](providers.md).

### Reading the numbers

- **High refusal share:** off-topic and injection traffic that gets past the rule guard still costs one call each. Tighten the rule patterns, lower `ban_at`, or put a Cloudflare rule in front.
- **High judge share:** many answers are being flagged. The knowledge is thin or the model is paraphrasing too freely.
- **Cost per answered message above your target:** shrink the passages (smaller chunks, fewer of them), shorten the instructions, cap output tokens, or choose a cheaper model.

## Calculator

Estimates cost from assumptions, for one or several model setups at once.

### Inputs

| Input | Range |
|---|---|
| Conversations per day | 0 to 10,000,000 |
| Messages per conversation | 1 to 100 |
| Outcome mix | Fractions that sum to 1: answered, refused, pleasantry, blocked |
| Setups | 1 to 6. The first is "current". Each picks an answer and judge model (or none for a stage) |
| Stage tokens | Average input, output, cache-read tokens and model requests per stage. Typed in, or loaded from real traffic or test runs |
| Daily cap (optional) | To compute how many conversations fit |

Token averages come from **traffic** when there are at least 50 samples for a stage, otherwise from **test runs**, otherwise you type them.

### Outputs

Per setup: cost per message, per conversation, per day and per month (30 days), a per-stage breakdown with shares, conversations per day that fit under the cap, and any unpriced models.

`blocked` and `pleasantry` messages cost nothing. `answered` and `refused` messages reach the model.

### Worked example 1: a modest sales site

Assumptions (prices are **examples only**, not current list prices):

| Item | Value |
|---|---|
| Conversations per day | 300 |
| Messages per conversation | 4, so 1,200 messages a day |
| Mix | 65% answered, 10% refused, 15% pleasantry, 10% blocked |
| Setup A, answer and judge | $0.15 per million input, $0.60 per million output |
| Answer stage averages | 1,800 input tokens, 150 output tokens |
| Judge stage averages | 100 input, 4 output per model-reaching message (the judge runs on roughly 10% of answered messages with about 1,000 input tokens) |
| Daily cap | $2.00 |

Messages that reach the model: `1,200 x (65% + 10%) = 900` a day.

| Stage | Calculation | Cost per message reaching the model |
|---|---|---:|
| Answer | 1,800 x 0.15 / 1,000,000 + 150 x 0.60 / 1,000,000 | $0.000360 |
| Judge | 100 x 0.15 / 1,000,000 + 4 x 0.60 / 1,000,000 | $0.000017 |
| Total | | $0.000377 |

| Result | Value |
|---|---:|
| Cost per day | 900 x 0.000377 = **$0.34** |
| Cost per message (all 1,200) | $0.00028 |
| Cost per conversation | $0.0011 |
| Cost per month (30 days) | **$10.19** |
| Conversations per day at the $2.00 cap | about **1,766** |

The cap is comfortable. A single bad day with ten times the traffic would still be under it.

### Worked example 2: comparing three setups

Same traffic, same token averages. Only the models change.

| Setup | Answer and judge model prices (in / out per million) | Cost per message reaching model | Per day | Per month | Conversations per day at $2.00 cap |
|---|---|---:|---:|---:|---:|
| A: current | $0.15 / $0.60 | $0.000377 | $0.34 | $10.19 | about 1,766 |
| B: cheaper | $0.10 / $0.40 | $0.000252 | $0.23 | $6.79 | about 2,650 |
| C: premium | $3.00 / $15.00 | $0.00801 | $7.21 | $216.27 | about 83 |

Reading it: setup C costs about 20 times more than A. If A passes your [test set](test-sets.md) with the same pass rate as C, choose A. If B passes too, choose B.

```mermaid
xychart-beta
    title "Estimated cost per month, same traffic (USD)"
    x-axis ["A current", "B cheaper", "C premium"]
    y-axis "USD per month" 0 --> 250
    bar [10.19, 6.79, 216.27]
```

### Worked example 3: what an attack costs

Say 5,000 off-topic messages arrive in a day and the rule guard catches 60% (they are blocked before any model). The other 2,000 each cost one answer call at setup A, $0.00036 each:

`2,000 x 0.00036 = $0.72`

That is over a third of the daily cap in one attack, and the scoring bans cut it short. Per-address scoring typically bans an address after a handful of messages, so the realistic cost is much lower. If you see this in **Abuse share**, add a Cloudflare WAF rule.

### Workflow

1. Run a [test set](test-sets.md) on each candidate setup. This fills the token averages.
2. Open the calculator, enter your expected traffic and mix.
3. Compare setups. Pick the cheapest one that passes your test set.
4. Set the daily cap two or three times above the expected daily cost.
