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

If the compare view gets traction, the next steps move the customer from comparing by hand
to never having to choose. Each phase produces the data the next one needs.

```
PHASE 0  COMPARE (this PoC)
  side-by-side + judge + merge; votes logged
  metric: comparisons per user, % of sessions that end in a pick

PHASE 1  COMPARE IN THE PRODUCT
  compare mode in the console playground; saved and shareable runs;
  "use this model" -> code snippet with the model id
  metric: compare -> paid inference conversion

PHASE 2  EVALUATE ON YOUR DATA
  upload 50-500 prompts or sample from logs; batch inference across models;
  rubric + judge (+ optional human review); cost vs quality frontier and a recommendation
  metric: % of customers who switch model after an eval; $ saved at equal quality

PHASE 3  ROUTE AUTOMATICALLY
  per-request router trained on votes + judge labels: a ranking problem under a cost
  constraint (or a contextual bandit with exploration); cascades: try a cheap model,
  escalate when confidence is low; customer policy (max cost, min quality, max latency)
  metric: quality at equal cost; % traffic routed; regret vs an oracle pick

PHASE 4  IMPROVE CONTINUOUSLY
  shadow-test new models on a sample of customer traffic and alert:
  "model X now beats your current model on 70% of your prompts at half the cost";
  distil winning answers into a smaller fine-tuned model (SFT, or DPO on preference pairs);
  detect drift in quality or traffic mix
  metric: cost per quality point over time; time to adopt a better model
```

**Why this order:** votes become eval sets, eval sets become router training data, and router
decisions plus preferences become fine-tuning pairs. That is the continuous learning loop:
signals from real use feed evaluation, which feeds optimisation.

**Risks to manage along the way:** judge drift (re-calibrate against human labels on a schedule),
feedback loops in routing (keep exploration traffic), privacy (opt-in, per-customer isolation),
and cost of evaluation itself (sample, cache, batch).
