# Database schema

Every Compare click and every vote is saved in one SQLite file, `data/compare.sqlite` by default.
Set `DB_PATH` to use another file. The tables are created by `app/store.py` on first start.

```
runs 1 ──── n results        one row per model in the run
runs 1 ──── 0..1 votes       at most one vote per run; a new vote replaces the old one
```

## runs

One row per Compare click.

| Column | Type | Meaning | Example |
|---|---|---|---|
| `run_id` | TEXT, primary key | Random 12-character id | `bb215bf7cc41` |
| `ts` | REAL | Time of the run, Unix seconds | `1764912345.2` |
| `prompt` | TEXT | The prompt as typed | `Explain precision vs recall.` |
| `models` | TEXT | JSON list of the models asked | `["openai-gpt-oss-120b", "qwen3.8-max"]` |
| `judge_model` | TEXT | The judge used, or NULL if judging was off | `anthropic-claude-sonnet-5.5` |
| `merged` | TEXT | The combined answer, or NULL if merge was off | `Combined answer: ...` |
| `overhead_cost_usd` | REAL | Cost of the judge and merge calls | `0.0021` |

## results

One row per model per run. Primary key is (`run_id`, `model`).

| Column | Type | Meaning | Example |
|---|---|---|---|
| `run_id` | TEXT | The run this answer belongs to | `bb215bf7cc41` |
| `model` | TEXT | Model id | `qwen3.8-max` |
| `ok` | INTEGER | 1 if the model answered, 0 on error or timeout | `1` |
| `error` | TEXT | Error message when `ok` is 0 | `model not found: nope` |
| `text` | TEXT | The full answer (partial text is kept on a timeout) | `Precision is ...` |
| `ttft_ms` | REAL | Time to first token, in milliseconds | `410.2` |
| `latency_ms` | REAL | Time to the last token, in milliseconds | `2100.5` |
| `prompt_tokens` | INTEGER | Tokens in the request | `21` |
| `completion_tokens` | INTEGER | Tokens in the answer | `180` |
| `cost_usd` | REAL | Cost of this call from the price table, NULL if the model has no price | `0.00112` |
| `judge_score` | REAL | Judge's score from 1 to 5, NULL if not judged | `4.0` |
| `judge_reason` | TEXT | Judge's one-line reason | `Correct and concise.` |

## votes

One row per run you voted on. Primary key is `run_id`.

| Column | Type | Meaning | Example |
|---|---|---|---|
| `run_id` | TEXT | The run voted on | `bb215bf7cc41` |
| `ts` | REAL | Time of the vote, Unix seconds | `1764912360.8` |
| `best_model` | TEXT | The model you marked best | `qwen3.8-max` |

## Useful queries

Open the file with `sqlite3 data/compare.sqlite`, then:

```sql
-- your picks per model
SELECT best_model, COUNT(*) FROM votes GROUP BY best_model;

-- runs where you disagreed with the judge
SELECT v.run_id, v.best_model,
       (SELECT model FROM results r WHERE r.run_id = v.run_id AND judge_score IS NOT NULL
        ORDER BY judge_score DESC, model LIMIT 1) AS judge_top
FROM votes v
WHERE v.best_model != judge_top;

-- average score, time and cost per model
SELECT model, AVG(judge_score), AVG(latency_ms), AVG(cost_usd)
FROM results WHERE ok = 1 GROUP BY model;
```

To start fresh, press "Start fresh" on the page, call `POST /api/reset`, or delete the file while
the server is stopped.
