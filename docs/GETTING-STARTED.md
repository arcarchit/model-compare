# Getting started

Model Compare sends one prompt to several models on DigitalOcean Inference at the same time and shows
the answers side by side, with a judge's score, the speed and the cost of each. This page covers what it
can do today and how to use each part.

## 1. Install and start

```
python -m venv .venv && . .venv/bin/activate     # or: uv venv && uv pip install -r requirements.txt
pip install -r requirements.txt
cp .env.example .env
uvicorn app.server:app --reload
```

Open http://localhost:8000.

**Two modes.** If `DO_MODEL_ACCESS_KEY` in `.env` is empty, the app runs on stand-in models: canned
answers with simulated speed, so everything works offline and costs nothing. Put your DigitalOcean model
access key there to call real models. The tag in the page header says which mode is on.

## 2. Compare models on one prompt

1. **Type a prompt** in the box at the top.
2. **Pick the models,** up to six. Three are ticked by default. Untick any you don't want. To add another, type its
   id in "add a model id" (the box suggests the ids the API lists) and press **Add**.
3. **Choose the extras.** "Judge scores" is on by default. Tick "Combined answer" to also get one merged
   answer.
4. **Press Compare.**

What you see:

- **One card per model,** filling in word by word as the model writes. Under each card: time to first
  token (TTFT), total time, tokens and cost. A model that fails or times out gets a red card, and the
  others carry on.
- **Judge scores.** Once every model is done, each card gets a score from 1 to 5 and a one-line reason.
  The top-scored card gets a green border.
- **Summary strip:** the top-judged model, the fastest, the cheapest, and the cost of the whole run
  including the judge and merge.
- **Combined answer** (if ticked): above the cards, one merged answer followed by "Where the models
  differ".

## 3. Vote and watch your stats

- **Vote.** Press **This one's best** on the card you think is best. Pressing another card's button
  changes your vote for that run.
- **Stats panel.** "Your votes so far", under the cards, updates after every run and vote. It shows how
  often your pick matched the judge's, and for each model: your picks, the judge's top picks, its average
  score, time and cost, and how many runs it was in.
- **Start fresh.** The button in the stats panel deletes all saved runs and votes after asking you to
  confirm.

## 4. Change the models, judge or limits

Edit `.env` and restart the server.

| Setting | What it does | Default |
|---|---|---|
| `CANDIDATE_MODELS` | Models ticked by default, comma separated | `openai-gpt-oss-120b,deepseek-v4.1-flash,qwen3.8-max` |
| `JUDGE_MODEL` | Model that scores the answers | `anthropic-claude-sonnet-5.5` |
| `MERGE_MODEL` | Model that writes the combined answer | `anthropic-claude-sonnet-5.5` |
| `MAX_TOKENS` | Longest answer per model, in tokens | `800` |
| `MODEL_TIMEOUT_S` | Seconds before a model's card is marked as timed out | `45` |
| `DB_PATH` | Where runs and votes are saved | `data/compare.sqlite` |

To see which model ids your key can use:

```
curl -s https://inference.do-ai.run/v1/models -H "Authorization: Bearer $DO_MODEL_ACCESS_KEY" | python -m json.tool
```

Add a price for any new model to `PRICES` in `app/config.py`, or its card shows "price n/a".

## 5. Run the mini eval

```
python -m eval.run_eval              # 24 prompts x the default models, judged
python -m eval.run_eval --limit 8    # a cheaper smoke run
python -m eval.run_eval --models openai-gpt-oss-120b,qwen3.8-max
```

It writes `eval/results/<timestamp>/rows.csv` and `summary.md`: mean judge score, win share, p50/p90 time
and cost per model, and win share by category (coding, reasoning, explain, writing). With a real key it
spends money: each prompt costs one call per model plus one judge call. Without a key it runs on the
stand-ins, which checks the pipeline but gives meaningless numbers.

## 6. See how it works inside

- **docs/WALKTHROUGH.md** follows one Compare click through every major function, with a sample input
  and output for each.
- **Trace a click yourself:** `DO_MODEL_ACCESS_KEY= python -m scripts.trace_compare "your prompt"` prints
  every call and event of one Compare click. It needs no key and no server.
- **docs/SCHEMA.md** describes the three database tables, with ready-to-run queries.
- **DESIGN.md** explains the design choices, trade-offs and roadmap.

## 7. API

The page uses these endpoints, and you can call them directly.

| Method and path | What it does |
|---|---|
| `GET /` | The page |
| `GET /api/config` | Mode, default models, available model ids, judge model |
| `POST /api/compare` | Runs a comparison; body `{"prompt", "models", "judge", "merge"}`; streams Server-Sent Events |
| `POST /api/vote` | Saves your pick; body `{"run_id", "best_model"}` |
| `GET /api/stats` | The numbers behind the stats panel |
| `POST /api/reset` | Deletes all runs and votes |

## 8. Tests

```
DO_MODEL_ACCESS_KEY= pytest -q
```

The tests run on the stand-in models, so they are free and take a few seconds.
