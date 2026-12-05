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
        row = self.db.execute("SELECT models FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row or best_model not in json.loads(row[0]):
            return False
        self.db.execute("INSERT OR REPLACE INTO votes VALUES (?,?,?)", (run_id, time.time(), best_model))
        self.db.commit()
        return True

    def stats(self) -> dict:
        """Per-model vote wins and judge-vs-human agreement: the first signal a router would learn from."""
        wins = dict(self.db.execute("SELECT best_model, COUNT(*) FROM votes GROUP BY best_model").fetchall())
        rows = self.db.execute(
            """SELECT v.run_id, v.best_model,
                      (SELECT model FROM results r WHERE r.run_id=v.run_id AND judge_score IS NOT NULL
                       ORDER BY judge_score DESC, model ASC LIMIT 1)
               FROM votes v"""
        ).fetchall()
        judged = [r for r in rows if r[2] is not None]
        agree = sum(1 for r in judged if r[1] == r[2])
        return {
            "votes": len(rows),
            "wins": wins,
            "judge_human_agreement": (agree / len(judged)) if judged else None,
        }
