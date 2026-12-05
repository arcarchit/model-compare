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

**Combined view = side-by-side + judge, merge optional.**
Side-by-side alone is a playground; it leaves the user to do the judging. A merged answer alone hides
disagreement, adds a call (cost and latency) and can introduce errors none of the models made.
Disagreement between models is itself useful signal, so the merge keeps a "where they differ" section
and is off by default.

**Own fan-out rather than a router.** DigitalOcean's Inference Router picks one model per request.
That serves a different job: it hides the choice, where this feature exposes it. The comparison
data this feature collects is exactly what a router needs to learn from (see roadmap).

**Stream and render as each model arrives.** The slowest model would otherwise set the wait for all.
Each model has its own timeout; a timeout or error marks that card and keeps the others, and partial
text is kept.

**Cost control.** N models means N times the cost. `max_tokens` is capped, the user picks the models,
and the run's total cost (including the judge) is shown, so the cost of comparing is visible too.

**Judge design.** LLM judges have known biases: preferring their own family, the first answer shown,
and longer answers. Mitigations here: the judge is not one of the candidates, answers are anonymised
and shuffled, the rubric says not to reward length, and the vote log measures judge-vs-human agreement
(`/api/stats`). I chose pointwise scores (N items, one call) over pairwise comparison (N² pairs);
pairwise is more reliable for close calls and is the next step for the top two.

**Server-side orchestration.** Keeps the API key off the client, lets one place enforce timeouts and
token caps, and lets us log results.

**Logging is a product decision, not a default.** Prompts are customer data. In the PoC, logs are local
SQLite. In the product, logging for improvement would be opt-in with a retention limit, and nothing
would train on customer prompts without consent.

**Stand-in models.** The app, tests and eval all run without a key on deterministic stand-in models.
That keeps tests fast and free and makes the demo work offline; the real client is a thin wrapper
over the OpenAI SDK.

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

**Why this order.** Each phase creates the labels that the next one learns from. Votes become evaluation
sets, evaluation sets become training data for the router, and router decisions together with user
preferences become fine-tuning pairs. That is a continuous learning loop: signals from real use feed
evaluation, and evaluation feeds optimisation.

**Risks to manage along the way.** The judge can drift, so it should be re-checked against human labels
on a schedule. A router can reinforce its own choices, so some traffic should always go to exploration.
Customer prompts are private, so logging must be opt-in and kept separate per customer. Finally,
evaluation itself costs money, so it should sample, cache and batch wherever it can.
