# Model Compare: design notes and roadmap

## 1. Problem

Customers on DigitalOcean Inference can pick from dozens of models and worry they picked the wrong one
for a given prompt ("Model FOMO"). "Right" has three parts that pull against each other:
**quality** for this prompt, **cost**, and **latency**. A leaderboard answers this for someone
else's prompts; the customer wants the answer for their own.

**Goal of the PoC:** for one prompt, show in a few seconds how several models compare on all three,
and give a defensible pick.

**Non-goals:** a public benchmark, production routing, auth/multi-tenancy, scale testing.

## 2. What I built

```
browser ──POST /api/compare──▶ FastAPI ──fan-out (async, per-model timeout)──▶ DO Inference
   ▲                              │                                            /v1/chat/completions
   │◀── SSE: delta/done/error ────┤                                            (stream=true)
   │◀── SSE: judge, merge ────────┤──▶ judge model (rubric, anonymised, shuffled)
   │                              └──▶ merge model (optional combined answer)
   └──POST /api/vote──────────────▶ SQLite (runs, results, votes)
```

- **Side-by-side cards** stream each model's answer as it arrives, with time to first token,
  total latency, tokens and cost.
- **Judge score** (1-5) with a one-line reason per answer; the top answer is highlighted.
- **Summary strip:** top judged, fastest, cheapest, and the cost of the whole run.
- **Combined answer** (toggle): one merged answer plus a "where the models differ" section.
- **Vote:** the user marks the best answer; votes are logged with the judge scores.
- **Mini eval:** 24 prompts in 4 categories run through every model; reports mean score,
  win share, p50/p90 latency and cost per win, overall and by category.

All model calls go through DigitalOcean Inference (OpenAI-compatible endpoint, model access key).

## 3. Key decisions and trade-offs

Each decision below lists the options, the criteria they were judged on, and the choice.

### 3.1 What the "combined view" shows

| Option | Helps the user decide | Shows where models disagree | Extra cost and wait | Risk of new errors |
|---|---|---|---|---|
| A. Side-by-side only | Low: the user does all the judging | Yes, but the user must spot it | None | None |
| B. One merged answer only | High | No: disagreement is hidden | One more call | Yes: the merge can add mistakes |
| C. Side-by-side + judge scores | High | Yes | One judge call | Low: the answers are untouched |

**Choice: C as the core, B as an optional toggle.** C gives a pick without hiding the evidence. The merge
stays off by default and keeps a "where the models differ" section, because disagreement is itself a signal.

### 3.2 Who calls the models

| Option | Exposes the model choice | Keeps the API key safe | One place for timeouts, caps, logging |
|---|---|---|---|
| A. DO Inference Router | No: it hides the choice | Yes | Partly |
| B. Browser calls DO directly | Yes | No: key in the browser | No |
| C. Own fan-out on the server | Yes | Yes | Yes |

**Choice: C.** The Router does a different job (pick one model for you). This feature exists to show the
choice, and the comparison data it collects is exactly what a router would learn from later (see roadmap).

### 3.3 How answers reach the page

| Option | First words on screen | One slow model blocks the others | Complexity |
|---|---|---|---|
| A. Wait for all, return one JSON | After the slowest model | Yes | Lowest |
| B. Browser polls for progress | Delayed by the poll interval | No | Medium, wasteful |
| C. Server-Sent Events (one-way stream) | As soon as any model writes | No | Low |
| D. WebSockets (two-way) | As soon as any model writes | No | Higher: two-way protocol not needed |

**Choice: C.** Data only flows server to browser, so a one-way stream is enough. Each model has its own
timeout; a failure marks that card and the others carry on, and partial text is kept.

### 3.4 How the judge scores

| Option | Judge calls for N answers | Reliable on close calls | Bias risk |
|---|---|---|---|
| A. Pointwise: a 1-5 score per answer | 1 (all answers in one prompt) | Medium | Position and length bias |
| B. Pairwise: "is X or Y better?" | N(N-1)/2, twice to swap order | High | Lower once order is swapped |
| C. Listwise: rank all answers | 1 | Medium | Position bias |

**Choice: A for now, B for the top two later.** Pointwise gives a score the page can show and the stats
can average, in one call. Bias is reduced by using a judge from outside the candidates, anonymising and
shuffling the answers, a rubric that says not to reward length, and checking the judge against your votes.

### 3.5 Which model judges

| Option | Self-preference bias | Cost |
|---|---|---|
| A. One of the candidates | High: models favour their own family | Same |
| B. A separate, strong model | Low | One strong-model call per run |

**Choice: B** (a Claude model, which is not among the candidates).

### 3.6 Web framework

| Option | Async built in (many model calls at once) | Streaming responses | Request checking from type hints | Weight |
|---|---|---|---|---|
| A. Flask | Limited | Possible, clumsy with async | No | Light |
| B. Django | Partial | Possible | No | Heavy: ORM, admin, templates unused |
| C. FastAPI | Yes | Yes (StreamingResponse) | Yes (Pydantic) | Light |

**Choice: C.** The core of the app is waiting on several network calls at once, which is what async
frameworks are for.

### 3.7 Where runs and votes are stored

| Option | Setup | Fits a single-user demo | Fits production |
|---|---|---|---|
| A. Nothing stored | None | No: no votes or stats | No |
| B. SQLite file | None | Yes | No: one writer, one machine |
| C. Postgres | A server to run | Overkill | Yes |

**Choice: B for the PoC, C in the product.** The table layout carries over unchanged.

### 3.8 How the code runs without a key

| Option | Free and fast | Works offline | Tests real API quirks |
|---|---|---|---|
| A. Always call DO | No | No | Yes |
| B. Recorded real responses | Yes | Yes | Partly, needs a key once |
| C. Stand-in models in code | Yes | Yes | No |

**Choice: C now, plus one real run with the key.** The stand-ins behave like the API where it matters
(streaming, token counts, unknown model ids fail, timeouts), and the real client is a thin wrapper over the
OpenAI SDK, so the swap is small.

### 3.9 Two policies that are not options tables

**Cost control.** Comparing N models costs N times one call. `max_tokens` is capped, the user picks the
models, and the page shows the run's total cost including the judge, so the cost of comparing is visible.

**Logging is a product decision.** Prompts are customer data. In the PoC, logs are local SQLite. In the
product, logging for improvement would be opt-in with a retention limit, and nothing would train on
customer prompts without consent.

## 4. Results

_To fill in after a real run on DigitalOcean Inference:_ the eval summary table (mean score, win share,
p50/p90 latency, cost per win by model and category), judge-vs-human agreement on ~20 hand-labelled
pairs, and one or two examples where the cheapest model was good enough.

## 5. Limits

- 24 prompts is a smoke test, not a benchmark; small score differences are noise.
- One judge model; no calibration against human labels beyond the vote log.
- Prices are a static table from DigitalOcean's pricing page and can drift.
- No auth, rate limiting or multi-user state.

## 6. Roadmap

If the compare view gets traction, the roadmap moves the customer from comparing models by hand to
never having to choose one. Each phase gives the customer something new, and each phase also produces
the data that the next phase needs.

**Phase 0: Compare (this PoC).** The customer types one prompt, sees how several models answer it side
by side, and sees a judge's score, the latency and the cost for each answer. They can also read one
combined answer that points out where the models disagree. What the customer gets is a quick,
evidence-based answer to the question "did I pick the right model for this prompt?". We would measure
success by how many comparisons each customer runs and by the share of sessions that end with the
customer picking a model.

**Phase 1: Compare inside the product.** The same compare view moves into the DigitalOcean console
playground, where customers already try models. Runs can be saved and shared with teammates, and a
"use this model" button gives the customer a ready code snippet with the chosen model id. What the
customer gets is a comparison that sits where they make the decision, and a one-click path from
choosing a model to calling it in their own code. The main measure here is how often a comparison
leads to paid inference on the chosen model.

**Phase 2: Evaluate on your own data.** One prompt is a weak basis for a decision, so in this phase the
customer uploads a set of 50 to 500 of their own prompts, or lets us sample them from their logs. We
run every prompt through several models in batch, score the answers with a rubric and a judge (with
optional human review), and plot quality against cost. What the customer gets is a recommendation
grounded in their real workload: for example, "this smaller model matches your current model on 92%
of your prompts at a third of the cost". We would measure the share of customers who switch models
after an evaluation, and the money they save at the same quality.

**Phase 3: Route automatically.** Instead of choosing one model for all traffic, the customer lets us
choose a model for each request. The router learns from the votes and judge scores collected in the
earlier phases. It is a ranking problem under a cost constraint, which can also be framed as a
contextual bandit that keeps exploring. It can also run cascades, where a cheap model answers first and
the request moves up to a stronger model only when confidence is low. The customer sets a policy, such
as a maximum cost, a minimum quality or a maximum latency, and the router respects it. What the customer
gets is the right model for each request without having to think about it. We would measure quality at
equal cost, the share of traffic that goes through the router, and the regret against an oracle that
always picks the best model.

**Phase 4: Improve continuously.** New models arrive all the time, so in this phase we test them in the
background on a sample of the customer's traffic and tell the customer when one is better, for example
"model X now beats your current model on 70% of your prompts at half the cost". We can also distil the
best answers into a smaller fine-tuned model for the customer, using supervised fine-tuning or DPO on
the preference pairs we have collected, and we watch for drift in quality or in the kind of traffic.
What the customer gets is a setup that keeps getting cheaper and better without any work on their side.
We would measure the cost per unit of quality over time and how quickly customers adopt a better model.

**How we would know the numbers are real.** Every phase above rests on a measurement, and
measurement is where most of the risk sits. Three things from search and ranking work carry over
directly. First, agreement between the judge and people should be reported with Cohen's kappa rather than
raw agreement. Kappa is the share of agreement beyond what chance alone would give, so two raters who both
pick "model A" 80% of the time agree often even when neither is paying attention, and kappa corrects for
that. Second, every win rate and average score should come with a confidence interval, computed by
bootstrapping, which means resampling the prompts many times and seeing how much the number moves. With 24
prompts, a five-point gap in win rate is usually inside that interval, and the report should say so instead
of declaring a winner. Third, pairwise votes can be turned into one ranking with a Bradley-Terry model,
which gives each model a strength score such that the chance one beats another depends on the gap between
their scores; this is the idea behind Elo ratings and public model arenas. Once routing is live in Phase 3,
the router should be judged the way search rankers are: offline with ranking metrics such as NDCG against
judged labels, and online with interleaving, where answers from two policies are mixed for the same user
and the user's choices reveal which policy is better with far less traffic than an A/B test needs.

**Why this order.** Each phase creates the labels that the next one learns from. Votes become evaluation
sets, evaluation sets become training data for the router, and router decisions together with user
preferences become fine-tuning pairs. That is a continuous learning loop: signals from real use feed
evaluation, and evaluation feeds optimisation.

**Risks to manage along the way.** The judge can drift, so it should be re-checked against human labels
on a schedule. A router can reinforce its own choices, so some traffic should always go to exploration.
Customer prompts are private, so logging must be opt-in and kept separate per customer. Finally,
evaluation itself costs money, so it should sample, cache and batch wherever it can.
