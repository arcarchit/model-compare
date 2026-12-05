# Review checklist

Plan: review on Saturday (about 1.5 h). On Monday you only add the key and run the eval
(about 45 min), before HighLevel at 2pm.

## SATURDAY: REVIEW (no key needed)

```
1 RUN IT (10 min)
  python -m venv .venv && . .venv/bin/activate
  pip install -r requirements.txt
  cp .env.example .env            # leave DO_MODEL_ACCESS_KEY empty
  pytest -q                       # expect 8 passed
  uvicorn app.server:app --reload # open http://localhost:8000

2 BROWSER CHECK (15 min). Never opened in a browser yet, so look for:
  [ ] header shows "stand-in models (no API key)" and the judge name
  [ ] 3 model chips are ticked by default
  [ ] Compare: 3 cards fill in word by word, at different speeds
  [ ] each card shows TTFT, total time, tokens and $ cost
  [ ] scores (★ n/5) and a reason appear; the top card gets a green border
  [ ] summary strip shows top judged, fastest, cheapest and the run cost
  [ ] tick "Combined answer" and rerun: the merged box appears above the cards
  [ ] "This one's best" turns green; the "Your votes so far" panel updates
      (picks, judge's top, agreement %); "Start fresh" empties it
  [ ] add a fake model id, e.g. "nope": its card shows an error, the others still finish
  [ ] narrow window: cards stack into one column
  Anything off -> note it; it's a one-file fix in app/static/index.html

3 READ AND MAKE IT YOURS (45 min)
  [ ] DESIGN.md: rewrite in your own voice wherever it doesn't sound like you
  [ ] DESIGN.md section 3: you'll be asked to defend these choices.
      Know them cold: judge != candidate, shuffled labels, pointwise vs pairwise,
      merge off by default, own fan-out vs DO's Inference Router
  [ ] DESIGN.md section 6 roadmap: add one line from your own ranking/routing work
  [ ] docs/WALKTHROUGH.md: one Compare click, function by function
  [ ] python -m scripts.trace_compare "your prompt": same, live
  [ ] skim app/compare.py (the core, ~180 lines). It's what they'll probe

4 DECIDE (5 min)
  [ ] submit as a zip, or push to a GitHub repo? (ask me if you want a repo set up)
  [ ] record a 2-3 min demo video? (only after Monday's real run)
```

## MONDAY MORNING: KEY + EVAL (about 45 min)

```
1 KEY (10 min)
  [ ] DO_MODEL_ACCESS_KEY=... in .env (serverless is prepaid: add a small balance)
  [ ] list live model ids:
      curl -s https://inference.do-ai.run/v1/models \
        -H "Authorization: Bearer $DO_MODEL_ACCESS_KEY" | python -m json.tool
  [ ] confirm these 4 are listed (checked against DO docs Dec 3):
        openai-gpt-oss-120b        $0.10 / $0.70 per 1M tokens
        deepseek-v4.1-flash        $0.30 / $1.20
        qwen3.8-max                $2.00 / $6.00
        anthropic-claude-sonnet-5.5  $2.00 / $10.00   (judge + merge)
      if any are missing, edit CANDIDATE_MODELS / JUDGE_MODEL in .env and PRICES in app/config.py
  [ ] optional 4th candidate: add a small cheap model from the list + its price

2 SMOKE (5 min)
  [ ] restart uvicorn; header now says "DigitalOcean Inference"; run one compare

3 EVAL (15 min; costs well under $1 at these prices)
  [ ] python -m eval.run_eval --limit 4     # cheap check first
  [ ] python -m eval.run_eval               # full 24 prompts
  [ ] label ~10 runs in the UI with "This one's best" -> /api/stats judge agreement

4 FINISH (15 min)
  [ ] paste eval/results/<latest>/summary.md into DESIGN.md section 4,
      plus 2 lines on what surprised you
  [ ] re-zip and reply to Nishanth
```

## CHANGED SINCE THE FIRST HANDOVER (Dec 3)

```
- llama-4-maverick removed from the defaults: DO's docs now list it as
  dedicated-only, so serverless calls would fail. Defaults are 3 models.
- qwen3.8-max price filled in ($2.00 / $6.00).
Dec 5:
- stand-in mode now rejects unknown model ids, as the real API does
  (so the "nope" check above shows an error); 8 tests
- DESIGN.md roadmap rewritten as prose: what the customer gets in each phase
- stats panel on the page: your picks per model, judge's top per model,
  agreement %, avg score / time / cost
- docs/WALKTHROUGH.md + scripts/trace_compare.py; sample I/O docstrings
- "Start fresh" button clears all runs and votes
- docs/GETTING-STARTED.md (features + how to use) and docs/SCHEMA.md (tables)
- DESIGN.md section 3 now one options x criteria table per decision;
  roadmap adds a measurement paragraph (kappa, bootstrap CIs,
  Bradley-Terry, NDCG, interleaving)
```
