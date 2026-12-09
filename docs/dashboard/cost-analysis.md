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
| Unpriced models | Models used that have no row in the price table. A model in the built-in catalog is still costed. A custom or local model with no row shows 0 |

!!! warning "Price every custom or local model"
    A model that is neither in the price table nor in the built-in `genai-prices` catalog shows `0` cost and cannot trigger a spend cap. The page lists models without a table row under *unpriced models*. Fix them on [Providers and pricing](providers.md).

### Reading the numbers

- **High refusal share:** off-topic and injection traffic that gets past the rule guard still costs one call each. Tighten the rule patterns, lower `ban_at`, or put a Cloudflare rule in front.
- **High judge share:** many answers are being flagged. The knowledge is thin or the model is paraphrasing too freely.
- **Cost per answered message above your target:** shrink the passages (smaller chunks, fewer of them), shorten the instructions, cap output tokens, or choose a cheaper model.

## Calculator

Estimates cost from assumptions, for one or several model setups at once. It is the pipeline's own `scb_core.pipeline.CostCalculator`, priced from the same price table (plus the `genai-prices` catalog) the pipeline uses to record spend, so the estimate and the recorded cost use the same prices.

### Inputs

| Input | Range |
|---|---|
| Conversations per day | 0 to 10,000,000 |
| Messages per conversation | 1 to 100 |
| Outcome mix | Fractions that sum to 1: answered, refused, pleasantry, blocked |
| Setups | 1 to 6. The first is "current". Each picks an answer and judge model (or none for a stage) |
| Stage tokens | Average input, output and cache-read tokens **per model request**, and model requests per stage run (1 unless output retries are on). Typed in, or loaded from real traffic or test runs |
| Daily cap (optional) | To compute how many conversations fit |

Token averages come from **traffic** when there are at least 50 samples for a stage, otherwise from **test runs**, otherwise you type them. Only stage rows that made a model request count, and tokens are divided by the requests behind them. A setup that names a provider that does not exist is refused with `422`.

### Outputs

Per setup: cost per message, per conversation, per day and per month (30 days), a per-stage breakdown with shares, conversations per day that fit under the cap, and any unpriced models.

`blocked` and `pleasantry` messages cost nothing. `answered` and `refused` messages make the answer call. The judge runs only for `answered` messages, and the calculator assumes it runs on every one of them, so the judge share it shows is an upper bound: in practice the judge only reviews flagged answers. A stage a setup leaves empty is skipped. Cost per stage run is the cost of one request times the stage's requests per run.

### Worked example 1: a modest sales site

Assumptions (prices are **examples only**, not current list prices):

| Item | Value |
|---|---|
| Conversations per day | 300 |
| Messages per conversation | 4, so 1,200 messages a day |
| Mix | 65% answered, 10% refused, 15% pleasantry, 10% blocked |
| Setup A, answer and judge | $0.15 per million input, $0.60 per million output |
| Answer stage averages | 1,800 input tokens, 150 output tokens, 1 request |
| Judge stage averages | 1,000 input tokens, 40 output tokens, 1 request |
| Daily cap | $2.00 |

The answer call runs for answered and refused messages (75% of messages). The judge runs for answered messages only (65%).

| Stage | Cost of one run | Runs per message | Cost per message |
|---|---:|---:|---:|
| Answer | 1,800 x 0.15 / 1,000,000 + 150 x 0.60 / 1,000,000 = $0.000360 | 0.75 | $0.000270 |
| Judge | 1,000 x 0.15 / 1,000,000 + 40 x 0.60 / 1,000,000 = $0.000174 | 0.65 | $0.000113 |
| Total | | | $0.000383 |

| Result | Value |
|---|---:|
| Cost per message (all 1,200) | $0.000383 |
| Cost per conversation | $0.0015 |
| Cost per day | 1,200 x 0.000383 = **$0.46** |
| Cost per month (30 days) | **$13.79** |
| Conversations per day at the $2.00 cap | about **1,305** |

The cap is comfortable. A single bad day with three times the traffic would still be under it.

### Worked example 2: comparing three setups

Same traffic, same token averages. Only the models change.

| Setup | Answer and judge model prices (in / out per million) | Cost per message | Per day | Per month | Conversations per day at $2.00 cap |
|---|---|---:|---:|---:|---:|
| A: current | $0.15 / $0.60 | $0.000383 | $0.46 | $13.79 | about 1,305 |
| B: cheaper | $0.10 / $0.40 | $0.000255 | $0.31 | $9.19 | about 1,958 |
| C: premium | $3.00 / $15.00 | $0.008078 | $9.69 | $290.79 | about 62 |

Reading it: setup C costs about 21 times more than A. If A passes your [test set](test-sets.md) with the same pass rate as C, choose A. If B passes too, choose B.

```mermaid
xychart-beta
    title "Estimated cost per month, same traffic (USD)"
    x-axis ["A current", "B cheaper", "C premium"]
    y-axis "USD per month" 0 --> 300
    bar [13.79, 9.19, 290.79]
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
