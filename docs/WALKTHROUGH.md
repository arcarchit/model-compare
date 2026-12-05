# Walkthrough: what happens when you click Compare

This page follows one Compare click from the browser to the database and back. Every sample input and output below comes from a real run of `scripts/trace_compare.py` in stand-in mode, trimmed for length. The prompt was "Explain the difference between precision and recall."

## The short version

The browser sends the prompt to the server. The server asks all the models at the same time and streams each answer back to the page as it is being written. When every answer is finished, the server asks a judge model to score them and, if you ticked it, asks a merge model to write one combined answer; these two calls also run at the same time. Finally the server saves the run to SQLite and tells the browser the run's id and total cost. A vote and the stats panel are two small follow-up calls.

```
Browser (index.html)
  │  POST /api/compare {prompt, models, judge, merge}
  ▼
server.compare  ──►  compare.run_compare  (async generator, yields events)
                        │
                        ├─► _call_one(model A) ─► client.stream_chat ─┐
                        ├─► _call_one(model B) ─► client.stream_chat ─┼─ all three at once,
                        ├─► _call_one(model C) ─► client.stream_chat ─┘  chunks merged in one queue
                        │
                        ├─► judge()  ─► client.complete ─┐  both at once,
                        └─► merge()  ─► client.complete ─┘  after all answers finish
  ◄── SSE events: start, delta…, done×3, judge, merge
server.compare  ──►  store.save_run  ──►  SSE event: end {run_id, total_cost_usd}

POST /api/vote   ──►  store.vote
GET  /api/stats  ──►  store.stats   (fills the "Your votes so far" panel)
```

## Step by step

### 0. Page load: `GET /api/config` (app/server.py, `config`)

The page asks which models exist and which are ticked by default.

- **Input:** nothing.
- **Output:** `{"mock": true, "defaults": ["openai-gpt-oss-120b", "deepseek-v4.1-flash", "qwen3.8-max"], "available": [...], "judge_model": "anthropic-claude-sonnet-5.5", ...}`

The page also calls `GET /api/stats` once to fill the stats panel.

### 1. Click Compare: `POST /api/compare` (app/server.py, `compare`)

The handler builds the right client with `make_client()` (the real DO client if `DO_MODEL_ACCESS_KEY` is set, otherwise `MockClient`) and returns a `StreamingResponse`. That means the HTTP response stays open and the server writes one line per event as things happen. This format is called Server-Sent Events (SSE).

- **Input:** `{"prompt": "Explain the difference between precision and recall.", "models": ["openai-gpt-oss-120b", "deepseek-v4.1-flash", "qwen3.8-max"], "judge": true, "merge": true}`
- **Output:** a stream of lines such as `data: {"type": "delta", "model": "openai-gpt-oss-120b", "text": "Here "}`

### 2. `run_compare(client, prompt, models, judge_model, do_judge, do_merge)` (app/compare.py)

This is the heart of the app. It is an async generator, which means it hands back events one at a time instead of returning one result at the end.

- **First event:** `{"type": "start", "models": [...], "judge_model": "anthropic-claude-sonnet-5.5"}`
- It then starts one `_call_one` task per model. Each task puts its chunks into a shared `asyncio.Queue`, and `run_compare` takes them out in arrival order. That is why, when you run `python -m scripts.trace_compare`, the printed lines show the three models' chunks mixed together rather than one model after another.

### 3. `_call_one(client, model, prompt, queue)` (app/compare.py)

Calls one model, forwards each text chunk to the queue, and times it.

- **Input:** `model="openai-gpt-oss-120b"`, `prompt="Explain the difference between precision and recall."`
- **While running, puts on the queue:** `{"type": "delta", "model": "openai-gpt-oss-120b", "text": "Here "}`, then `"is "`, and so on.
- **Last thing it puts on the queue:** `{"type": "done", "model": "openai-gpt-oss-120b", "text": "Here is a step-by-step take.\n\n1. Restate the question: ...", "ttft_ms": 41.2, "latency_ms": 921.4, "prompt_tokens": 13, "completion_tokens": 72, "cost_usd": 0.0000468}`
- **Returns:** the same facts as a `ModelResult` object, which `run_compare` keeps for the judge, the merge and saving.
- `ttft_ms` is time to first token (how long before the first word appeared) and `latency_ms` is time to the last word.
- On a timeout or an API error it puts an `{"type": "error", "model": ..., "error": "..."}` event instead, and the page shows that card in red while the other models carry on.

### 4. `client.stream_chat(model, messages, max_tokens)` (app/providers.py)

The only place that talks to a model while answers stream. In real mode it calls DO Inference's OpenAI-compatible `/chat/completions` endpoint with `stream=True`.

- **Input:** `model="openai-gpt-oss-120b"`, `messages=[{"role": "system", "content": "You are a helpful assistant. Answer clearly and concisely."}, {"role": "user", "content": "Explain the difference between precision and recall."}]`
- **Yields:** many `Delta(text="Here ")`, `Delta(text="is ")`, … as the model writes, then exactly one `Usage(prompt_tokens=13, completion_tokens=72)` at the end. Usage is what the cost is computed from.

### 5. `done` events

`run_compare` passes each `done` (or `error`) event straight on to the page, in whatever order the models finish. The page uses it to stamp the card's time and cost.

### 6. `judge(client, judge_model, prompt, results)` (app/compare.py)

Runs only after every answer is in. It shuffles the answers, labels them A, B and C so the judge cannot see which model wrote what, and asks the judge for a JSON score from 1 to 5 for each.

- **Input:** the prompt and the three successful results.
- **Calls:** `client.complete("anthropic-claude-sonnet-5.5", messages, max_tokens=600)`
- **The judge's raw reply:** `{"scores": {"A": {"score": 3, "reason": "..."}, "B": {"score": 2, ...}, "C": {"score": 3, ...}}}`
- **Returns (labels mapped back to model names, plus the judge call's cost in USD):** `({"qwen3.8-max": {"score": 3.0, "reason": "..."}, "deepseek-v4.1-flash": {"score": 2.0, ...}, "openai-gpt-oss-120b": {"score": 3.0, ...}}, 0.0011)`
- **Event to the page:** `{"type": "judge", "scores": {...}, "ranking": [...], "cost_usd": ...}`. The page puts a score badge on each card and highlights the top one.

### 7. `merge(client, merge_model, prompt, results)` (app/compare.py)

Only when the merge box is ticked. It runs at the same time as the judge.

- **Calls:** `client.complete("anthropic-claude-sonnet-5.5", messages, max_tokens=800)`
- **Returns:** `("Combined answer: ...\n\nWhere the models differ\n- ...", 0.0021)`, the text plus the merge call's cost in USD.
- **Event to the page:** `{"type": "merge", "text": "...", "cost_usd": ...}`

### 8. `store.save_run(...)` (app/store.py)

Back in `server.compare`, after the generator ends, the run is written to SQLite: one row in `runs` and one row per model in `results`.

- **Input:** the prompt, the model list, the judge model, every result, and the judge scores.
- **Returns:** a run id such as `"bb215bf7cc41"`.
- **Last event to the page:** `{"type": "end", "run_id": "bb215bf7cc41", "total_cost_usd": 0.0026456}`

### 9. Click "This one's best": `POST /api/vote` → `store.vote(run_id, best_model)`

- **Input:** `{"run_id": "bb215bf7cc41", "best_model": "openai-gpt-oss-120b"}`
- **Output:** `{"ok": true}`. A second vote on the same run replaces the first.

### 10. Stats panel: `GET /api/stats` → `store.stats()`

- **Output:** `{"runs": 1, "votes": 1, "wins": {"openai-gpt-oss-120b": 1}, "judge_human_agreement": 1.0, "models": {"openai-gpt-oss-120b": {"runs": 1, "wins": 1, "judge_top": 1, "avg_score": 3.0, "avg_latency_ms": 921.4, "avg_cost_usd": 0.0000468}, ...}}`
- `judge_human_agreement` is the share of voted runs where your pick was also the judge's top answer.

## How to learn it yourself

1. **Run the trace.** `DO_MODEL_ACCESS_KEY= python -m scripts.trace_compare "your prompt"` prints every call above, with its input and output, for your own prompt. It needs no key and no server.
2. **Read the docstrings.** Each function named here has a docstring with a sample input and output, so hovering over a call in VS Code shows you what goes in and comes out.
3. **Step through it in the debugger.** In VS Code, set breakpoints in `run_compare` and `_call_one` in app/compare.py, start the server with the Python debugger (`uvicorn app.server:app` as a launch target), and click Compare. Because the three model calls run concurrently, the debugger will hop between them; that hopping is the concurrency made visible.
4. **Watch the wire.** Open the browser's developer tools, go to the Network tab, click Compare, and open the `compare` request. The EventStream view shows each SSE event as it arrives.
