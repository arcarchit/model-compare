"""SQLite log of runs, per-model results and user votes.

This is the seed of the preference dataset the roadmap builds on
(eval sets -> router training data -> fine-tuning pairs).
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, ts REAL, prompt TEXT, models TEXT,
  judge_model TEXT, merged TEXT, overhead_cost_usd REAL
);
CREATE TABLE IF NOT EXISTS results (
  run_id TEXT, model TEXT, ok INTEGER, error TEXT, text TEXT,
  ttft_ms REAL, latency_ms REAL, prompt_tokens INTEGER, completion_tokens INTEGER,
  cost_usd REAL, judge_score REAL, judge_reason TEXT,
  PRIMARY KEY (run_id, model)
);
CREATE TABLE IF NOT EXISTS votes (
  run_id TEXT, ts REAL, best_model TEXT, PRIMARY KEY (run_id)
);
"""


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)

    def save_run(self, res, judge_model: str | None) -> str:
        """Write one finished comparison to SQLite and return its new run id.

        Input:  a CompareResult with 3 model results, judge scores and maybe a merged answer
        Writes: 1 row in `runs`, 1 row per model in `results` (text, timings, tokens, cost, judge score)
        Output: "97af744ab084"
        """
        run_id = uuid.uuid4().hex[:12]
        self.db.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?)",
            (run_id, time.time(), res.prompt, json.dumps(list(res.results)), judge_model, res.merged, res.overhead_cost_usd),
        )
        for m, r in res.results.items():
            sc = res.scores.get(m, {})
            self.db.execute(
                "INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, m, int(r.ok), r.error, r.text, r.ttft_ms, r.latency_ms, r.prompt_tokens,
                 r.completion_tokens, r.cost_usd, sc.get("score"), sc.get("reason")),
            )
        self.db.commit()
        return run_id

    def vote(self, run_id: str, best_model: str) -> bool:
        """Record the user's pick for a run; a second vote on the same run replaces the first.

        Input:  run_id="97af744ab084", best_model="qwen3.8-max"
        Output: True, or False if the run doesn't exist or that model wasn't in it
        """
        row = self.db.execute("SELECT models FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row or best_model not in json.loads(row[0]):
            return False
        self.db.execute("INSERT OR REPLACE INTO votes VALUES (?,?,?)", (run_id, time.time(), best_model))
        self.db.commit()
        return True

    def reset(self) -> None:
        """Delete every run, result and vote, so the stats panel starts again from zero.

        Input:  nothing
        Output: None; afterwards stats() returns {"runs": 0, "votes": 0, ...}
        """
        for table in ("votes", "results", "runs"):
            self.db.execute(f"DELETE FROM {table}")
        self.db.commit()

    def stats(self) -> dict:
        """Summary of everything logged so far: the first signal a router would learn from.

        Example output after 3 runs and 2 votes:
            {"runs": 3, "votes": 2,
             "judge_human_agreement": 0.5,      # in 1 of 2 voted runs you picked the judge's top answer
             "models": {"qwen3.8-max": {"runs": 3, "wins": 1, "judge_top": 2, "avg_score": 4.3,
                                        "avg_latency_ms": 2100.0, "avg_cost_usd": 0.0031}, ...}}
        """
        runs = self.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        rows = self.db.execute(
            """SELECT v.run_id, v.best_model,
                      (SELECT model FROM results r WHERE r.run_id=v.run_id AND judge_score IS NOT NULL
                       ORDER BY judge_score DESC, model ASC LIMIT 1)
               FROM votes v"""
        ).fetchall()
        judged = [r for r in rows if r[2] is not None]
        agree = sum(1 for r in judged if r[1] == r[2])

        models: dict[str, dict] = {}
        for m, n, avg_s, avg_l, avg_c in self.db.execute(
            """SELECT model, COUNT(*), AVG(judge_score), AVG(latency_ms), AVG(cost_usd)
               FROM results WHERE ok=1 GROUP BY model"""
        ):
            models[m] = {"runs": n, "wins": 0, "judge_top": 0,
                         "avg_score": round(avg_s, 2) if avg_s is not None else None,
                         "avg_latency_ms": round(avg_l, 1) if avg_l is not None else None,
                         "avg_cost_usd": avg_c}
        for m, n in self.db.execute("SELECT best_model, COUNT(*) FROM votes GROUP BY best_model"):
            models.setdefault(m, {"runs": 0, "wins": 0, "judge_top": 0})["wins"] = n
        for (m,) in self.db.execute(
            """SELECT (SELECT model FROM results r WHERE r.run_id=x.run_id AND judge_score IS NOT NULL
                       ORDER BY judge_score DESC, model ASC LIMIT 1) FROM runs x"""
        ):
            if m is not None:
                models.setdefault(m, {"runs": 0, "wins": 0, "judge_top": 0})["judge_top"] += 1
        return {
            "runs": runs,
            "votes": len(rows),
            "wins": {m: v["wins"] for m, v in models.items() if v["wins"]},
            "judge_human_agreement": (agree / len(judged)) if judged else None,
            "models": models,
        }
