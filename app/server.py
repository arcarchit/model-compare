"""FastAPI app: one page, a streaming compare endpoint, and a vote endpoint.

Run:  uvicorn app.server:app --reload    (from the project root)
With no DO_MODEL_ACCESS_KEY set it runs against stand-in models.
"""
from __future__ import annotations

import json
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .compare import CompareResult, run_compare
from .config import PRICES, settings
from .providers import DOInferenceClient, MockClient
from .store import Store

app = FastAPI(title="Model Compare (DigitalOcean Inference)")
STATIC = os.path.join(os.path.dirname(__file__), "static")


def make_client():
    if settings.mock:
        # stand-ins answer for every model in the price table plus the configured ones
        known = settings.candidates + [settings.judge_model, settings.merge_model] + list(PRICES)
        return MockClient(sorted(set(known)))
    return DOInferenceClient(settings.api_key, settings.base_url, settings.timeout_s)


client = make_client()
store = Store(settings.db_path)


class CompareIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    models: list[str] = Field(min_length=1, max_length=6)
    judge: bool = True
    merge: bool = False


class VoteIn(BaseModel):
    run_id: str
    best_model: str


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/config")
async def config():
    """Called once when the page loads.

    Output: {"mock": true, "defaults": ["openai-gpt-oss-120b", ...], "available": [...all ids...],
             "judge_model": "anthropic-claude-sonnet-5.5", "merge_model": "...", "error": null}
    """
    try:
        available = await client.list_models()
    except Exception as e:  # key missing/expired: still let the page load
        available, err = [], str(e)[:200]
    else:
        err = None
    return {
        "mock": settings.mock,
        "defaults": settings.candidates,
        "available": available,
        "judge_model": settings.judge_model,
        "merge_model": settings.merge_model,
        "error": err,
    }


@app.post("/api/compare")
async def compare(body: CompareIn):
    """Called when you click Compare. Streams run_compare's events to the browser as
    Server-Sent Events, saves the run, then sends a final "end" event.

    Request: {"prompt": "Explain precision vs recall.", "models": ["openai-gpt-oss-120b", "qwen3.8-max"],
              "judge": true, "merge": false}
    Response (a stream of lines):
      data: {"type": "start", ...}
      data: {"type": "delta", "model": "qwen3.8-max", "text": "Precision "}
      ...
      data: {"type": "end", "run_id": "97af744ab084", "total_cost_usd": 0.0026}
    """
    models = list(dict.fromkeys(body.models))  # de-dupe, keep order

    async def events():
        res = CompareResult(prompt=body.prompt)
        async for ev in run_compare(client, body.prompt, models, settings, body.judge, body.merge, result=res):
            yield f"data: {json.dumps(ev)}\n\n"
        run_id = store.save_run(res, settings.judge_model if body.judge else None)
        total = sum(r.cost_usd or 0 for r in res.results.values()) + res.overhead_cost_usd
        yield f"data: {json.dumps({'type': 'end', 'run_id': run_id, 'total_cost_usd': total})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/vote")
def vote(body: VoteIn):
    """Called when you click "This one's best".

    Request: {"run_id": "97af744ab084", "best_model": "qwen3.8-max"}
    Output:  {"ok": true}, or HTTP 404 for an unknown run or a model that wasn't in it
    """
    if not store.vote(body.run_id, body.best_model):
        raise HTTPException(404, "unknown run or model")
    return {"ok": True}


@app.get("/api/stats")
def stats():
    """Feeds the "Your votes so far" panel; see Store.stats for the shape.
    """
    return store.stats()


@app.post("/api/reset")
def reset():
    """Called by "Start fresh" in the stats panel: clears all runs and votes.

    Request: no body
    Output:  {"ok": true}
    """
    store.reset()
    return {"ok": True}
