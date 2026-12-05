"""The compare pipeline: fan out -> judge -> merge.

`run_compare` is an async generator of events, so the server can stream them
to the browser (SSE) and the eval script can consume the same pipeline.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator

from .config import Settings, cost_usd
from .providers import Delta, ModelClient, Usage

SYSTEM = "You are a helpful assistant. Answer clearly and concisely."


@dataclass
class ModelResult:
    model: str
    text: str = ""
    ok: bool = True
    error: str | None = None
    ttft_ms: float | None = None
    latency_ms: float | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float | None = None


@dataclass
class CompareResult:
    prompt: str
    results: dict[str, ModelResult] = field(default_factory=dict)
    scores: dict[str, dict] = field(default_factory=dict)
    merged: str | None = None
    overhead_cost_usd: float = 0.0


# ---------------------------------------------------------------- fan-out

async def _call_one(client: ModelClient, model: str, prompt: str, s: Settings, q: asyncio.Queue) -> ModelResult:
    r = ModelResult(model=model)
    t0 = time.perf_counter()
    try:
        async with asyncio.timeout(s.timeout_s):
            msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
            async for ev in client.stream_chat(model, msgs, s.max_tokens):
                if isinstance(ev, Delta):
                    if r.ttft_ms is None:
                        r.ttft_ms = (time.perf_counter() - t0) * 1000
                    r.text += ev.text
                    await q.put({"type": "delta", "model": model, "text": ev.text})
                elif isinstance(ev, Usage):
                    r.prompt_tokens, r.completion_tokens = ev.prompt_tokens, ev.completion_tokens
    except TimeoutError:
        r.ok, r.error = False, f"timed out after {s.timeout_s:.0f}s"
    except Exception as e:  # one bad model must not sink the comparison
        r.ok, r.error = False, f"{type(e).__name__}: {e}"[:300]
    r.latency_ms = (time.perf_counter() - t0) * 1000
    r.cost_usd = cost_usd(model, r.prompt_tokens, r.completion_tokens)
    if r.ok:
        await q.put({"type": "done", **_public(r)})
    else:
        await q.put({"type": "error", "model": model, "error": r.error, "text": r.text})
    return r


def _public(r: ModelResult) -> dict:
    return {
        "model": r.model,
        "text": r.text,
        "ttft_ms": round(r.ttft_ms, 1) if r.ttft_ms is not None else None,
        "latency_ms": round(r.latency_ms, 1) if r.latency_ms is not None else None,
        "prompt_tokens": r.prompt_tokens,
        "completion_tokens": r.completion_tokens,
        "cost_usd": r.cost_usd,
    }


# ---------------------------------------------------------------- judge

JUDGE_TEMPLATE = """You are grading answers from different AI models to the same user prompt.
Grade each answer on its own merits, from 1 (poor) to 5 (excellent), using this rubric:
- Correct: no factual or logical errors.
- Complete: addresses everything the prompt asks.
- Clear and concise: no padding, easy to act on.
Do not reward length. Ignore the order the answers appear in.

## User prompt
{prompt}

{answers}

Return ONLY JSON of the form:
{{"scores": {{"A": {{"score": 1-5, "reason": "<one short sentence>"}}, ...}}}}"""


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("judge returned no JSON")
    return json.loads(m.group(0))


async def judge(client: ModelClient, prompt: str, answers: dict[str, str], s: Settings, seed: int | None = None) -> tuple[dict, float]:
    """Pointwise rubric scores. Answers are shuffled and anonymised (A, B, ...)
    to reduce position bias and brand bias. Returns ({model: {score, reason}}, cost)."""
    models = list(answers)
    random.Random(seed).shuffle(models)
    labels = {chr(ord("A") + i): m for i, m in enumerate(models)}
    block = "\n\n".join(f"### Answer {lab}\n{answers[m]}" for lab, m in labels.items())
    msg = [{"role": "user", "content": JUDGE_TEMPLATE.format(prompt=prompt, answers=block)}]
    text, usage = await client.complete(s.judge_model, msg, 600)
    cost = cost_usd(s.judge_model, usage.prompt_tokens, usage.completion_tokens) or 0.0
    raw = _parse_json(text).get("scores", {})
    out = {}
    for lab, m in labels.items():
        v = raw.get(lab)
        if isinstance(v, dict) and "score" in v:
            out[m] = {"score": float(v["score"]), "reason": str(v.get("reason", ""))[:200]}
    return out, cost


# ---------------------------------------------------------------- merge

MERGE_TEMPLATE = """Several AI models answered the same prompt. Write ONE best combined answer.
Keep what they agree on, fix anything wrong, and keep it concise.
Then add a short section "Where the models differ" listing real disagreements, naming the model for each.
Do not invent facts that none of the answers support.

## User prompt
{prompt}

{answers}"""


async def merge(client: ModelClient, prompt: str, answers: dict[str, str], s: Settings) -> tuple[str, float]:
    block = "\n\n".join(f"### {m}\n{a}" for m, a in answers.items())
    msg = [{"role": "user", "content": MERGE_TEMPLATE.format(prompt=prompt, answers=block)}]
    text, usage = await client.complete(s.merge_model, msg, s.max_tokens)
    return text, cost_usd(s.merge_model, usage.prompt_tokens, usage.completion_tokens) or 0.0


# ---------------------------------------------------------------- pipeline

async def run_compare(
    client: ModelClient,
    prompt: str,
    models: list[str],
    s: Settings,
    do_judge: bool = True,
    do_merge: bool = False,
    result: CompareResult | None = None,
) -> AsyncIterator[dict]:
    res = result if result is not None else CompareResult(prompt=prompt)
    q: asyncio.Queue = asyncio.Queue()
    yield {"type": "start", "models": models, "judge_model": s.judge_model if do_judge else None}

    tasks = [asyncio.create_task(_call_one(client, m, prompt, s, q)) for m in models]
    pending = len(tasks)
    while pending:
        ev = await q.get()
        if ev["type"] in ("done", "error"):
            pending -= 1
        yield ev
    for t in tasks:
        r = t.result()
        res.results[r.model] = r

    answers = {m: r.text for m, r in res.results.items() if r.ok and r.text.strip()}

    # judge and merge are independent, so run them concurrently
    jobs = {}
    if do_judge and len(answers) >= 1:
        jobs["judge"] = asyncio.create_task(judge(client, prompt, answers, s))
    if do_merge and len(answers) >= 2:
        jobs["merge"] = asyncio.create_task(merge(client, prompt, answers, s))

    for name, task in jobs.items():
        try:
            out, cost = await task
        except Exception as e:
            yield {"type": f"{name}_error", "error": f"{type(e).__name__}: {e}"[:300]}
            continue
        res.overhead_cost_usd += cost
        if name == "judge":
            res.scores = out
            ranking = sorted(out, key=lambda m: -out[m]["score"])
            yield {"type": "judge", "scores": out, "ranking": ranking, "cost_usd": cost}
        else:
            res.merged = out
            yield {"type": "merge", "text": out, "cost_usd": cost}
