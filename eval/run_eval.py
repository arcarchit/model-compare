"""Mini offline eval: run every prompt through every candidate model, judge the
answers, and summarise quality, cost and latency per model and per category.

    python -m eval.run_eval                     # uses .env; stand-in models if no key
    python -m eval.run_eval --models a,b,c --limit 8

Writes eval/results/<timestamp>/{rows.csv,summary.md}. With a real key this
spends money: N prompts x (M models + 1 judge call).
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import statistics
import time
from collections import defaultdict

from app.compare import CompareResult, run_compare
from app.config import settings
from app.server import make_client


async def run_one(client, row, models, sem):
    async with sem:
        res = CompareResult(prompt=row["prompt"])
        async for _ in run_compare(client, row["prompt"], models, settings, True, False, res):
            pass
        return row, res


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=",".join(settings.candidates))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=4)
    a = ap.parse_args()
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    rows = [json.loads(l) for l in open(os.path.join(os.path.dirname(__file__), "prompts.jsonl"))]
    if a.limit:
        rows = rows[: a.limit]

    client = make_client()
    sem = asyncio.Semaphore(a.concurrency)
    t0 = time.time()
    done = await asyncio.gather(*(run_one(client, r, models, sem) for r in rows))

    out_dir = os.path.join(os.path.dirname(__file__), "results", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    flat = []
    for row, res in done:
        top = max((s["score"] for s in res.scores.values()), default=None)
        winners = [m for m, s in res.scores.items() if s["score"] == top]
        for m, r in res.results.items():
            sc = res.scores.get(m, {}).get("score")
            flat.append({
                "id": row["id"], "category": row["category"], "model": m, "ok": r.ok,
                "score": sc, "win": (1 / len(winners)) if m in winners else 0.0,
                "latency_ms": r.latency_ms, "ttft_ms": r.ttft_ms, "cost_usd": r.cost_usd,
                "judge_cost_usd": res.overhead_cost_usd,
            })
    with open(os.path.join(out_dir, "rows.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(flat[0]))
        w.writeheader()
        w.writerows(flat)

    by_model = defaultdict(list)
    by_cat = defaultdict(lambda: defaultdict(list))
    for x in flat:
        by_model[x["model"]].append(x)
        by_cat[x["category"]][x["model"]].append(x)

    lines = [f"# Mini eval ({'stand-in models' if settings.mock else 'DigitalOcean Inference'})", "",
             f"{len(rows)} prompts x {len(models)} models, judge `{settings.judge_model}`, {time.time() - t0:.0f}s", "",
             "| model | mean score | win share | errors | p50 latency | p90 latency | total cost | cost per win |",
             "|---|---|---|---|---|---|---|---|"]
    for m in models:
        xs = by_model[m]
        scores = [x["score"] for x in xs if x["score"] is not None]
        wins = sum(x["win"] for x in xs)
        lats = [x["latency_ms"] for x in xs if x["ok"]]
        costs = [x["cost_usd"] for x in xs if x["cost_usd"] is not None]
        total = sum(costs) if costs else None
        lines.append(
            f"| {m} | {statistics.mean(scores):.2f} | {wins / len(rows):.0%} | {sum(not x['ok'] for x in xs)} | "
            f"{pct(lats, .5) or 0:.0f}ms | {pct(lats, .9) or 0:.0f}ms | "
            f"{'$%.4f' % total if total is not None else 'n/a'} | "
            f"{('$%.5f' % (total / wins)) if total is not None and wins else 'n/a'} |"
            if scores else f"| {m} | – | – | {len(xs)} | – | – | – | – |"
        )
    lines += ["", "## Win share by category", "", "| category | " + " | ".join(models) + " |",
              "|---|" + "---|" * len(models)]
    for cat, per in by_cat.items():
        n = len({x["id"] for xs in per.values() for x in xs})
        lines.append(f"| {cat} | " + " | ".join(f"{sum(x['win'] for x in per[m]) / n:.0%}" for m in models) + " |")
    lines += ["", "Win share splits ties evenly. Scores come from one LLM judge, so read them as a signal, not ground truth;",
              "check judge-vs-human agreement on a labelled sample before trusting small differences."]
    open(os.path.join(out_dir, "summary.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nwrote {out_dir}")


if __name__ == "__main__":
    asyncio.run(main())
