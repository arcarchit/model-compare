# Model Compare: one prompt, many models, one view

A proof of concept for "Model FOMO": a user types one prompt, several models on
**DigitalOcean Inference** answer it in parallel, and the page shows the answers side by side
with latency, tokens and cost, a judge score for each, an optional combined answer,
and a "this one's best" vote that is logged for later use.

New here? Start with [docs/GETTING-STARTED.md](docs/GETTING-STARTED.md). Design choices, trade-offs and the roadmap are in [DESIGN.md](DESIGN.md), and the database tables are in [docs/SCHEMA.md](docs/SCHEMA.md). Review and submit steps are in [REVIEW-CHECKLIST.md](REVIEW-CHECKLIST.md).

## Run it

```
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add DO_MODEL_ACCESS_KEY, or leave empty for stand-in models
uvicorn app.server:app --reload
# open http://localhost:8000
```

With no key the app runs on **stand-in models** (canned answers with simulated latency),
so the UI, tests and eval run without an account or spend. The header shows which mode is on.

Before a real run, list live model IDs and update `CANDIDATE_MODELS` / `JUDGE_MODEL` in `.env`:

```
curl -s https://inference.do-ai.run/v1/models -H "Authorization: Bearer $DO_MODEL_ACCESS_KEY" | python -m json.tool
```

## Mini eval

```
python -m eval.run_eval                 # 24 prompts x 3 default models, judged
python -m eval.run_eval --limit 8       # cheaper smoke run
```

Writes `eval/results/<timestamp>/rows.csv` and `summary.md`: mean judge score, win share,
p50/p90 latency, cost and cost per win per model, plus win share by category
(coding, reasoning, explain, writing). With a real key this spends money:
prompts x (models + 1 judge call).

## Tests

```
pytest -q
```

Covers the parallel fan-out, one model failing without sinking the rest, timeouts that keep
partial text, the judge mapping shuffled labels back to models, the vote log, and the HTTP API.

## Layout

```
app/config.py      settings, default models, price table (USD per 1M tokens)
app/providers.py   DigitalOcean Inference client (OpenAI SDK) + stand-in client
app/compare.py     fan-out -> judge -> merge pipeline, as a stream of events
app/store.py       SQLite log of runs, results and votes
app/server.py      FastAPI: page, /api/compare (SSE), /api/vote, /api/stats
app/static/        single-page UI, no build step
eval/              prompt set + offline eval script
scripts/           trace_compare.py: prints every call of one Compare click
docs/              GETTING-STARTED, WALKTHROUGH (one click end to end), SCHEMA
tests/             pytest suite (runs on stand-in models)
```

## Learn the code

Read docs/WALKTHROUGH.md, which follows one Compare click through every major function with a
sample input and output for each. To see the same thing for your own prompt, run:

```
DO_MODEL_ACCESS_KEY= python -m scripts.trace_compare "your prompt here"
```
