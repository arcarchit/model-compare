"""Trace one Compare click end to end and print every major call with its input and output.

    DO_MODEL_ACCESS_KEY= python -m scripts.trace_compare            # stand-in models, free
    python -m scripts.trace_compare "your prompt here"              # with a key: real models, small spend

It drives the real FastAPI app through its HTTP routes, exactly as the browser does,
and wraps the main functions so each call prints what went in and what came out.
Read it top to bottom next to docs/WALKTHROUGH.md.
"""
from __future__ import annotations

import functools
import contextvars
import inspect
import json
import os
import sys

os.environ.setdefault("DB_PATH", ":memory:")

from fastapi.testclient import TestClient  # noqa: E402

from app import compare, server  # noqa: E402

# per-task indent: the three model calls run concurrently, so each keeps its own depth
DEPTH = contextvars.ContextVar("depth", default=0)


def short(x, n=160):
    if hasattr(x, "__dataclass_fields__"):
        x = {k: getattr(x, k) for k in x.__dataclass_fields__}
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    s = s.replace("\n", "\\n")
    return s if len(s) <= n else s[:n] + f"... ({len(s)} chars)"


def log(msg):
    print("  " * DEPTH.get() + msg)


def trace(name, fn, show_args=None):
    """Wrap a sync, async or async-generator function so each call logs its args and result."""
    pick = show_args or (lambda a, k: {**{f"arg{i}": v for i, v in enumerate(a)}, **k})

    if inspect.isasyncgenfunction(fn):
        @functools.wraps(fn)
        async def gen(*a, **k):
            log(f"-> {name}({short(pick(a, k))})")
            tok = DEPTH.set(DEPTH.get() + 1)
            n = 0
            async for item in fn(*a, **k):
                n += 1
                is_delta = type(item).__name__ == "Delta" or (isinstance(item, dict) and item.get("type") == "delta")
                if not is_delta or n <= 2:
                    log(f"yield {short(item)}")
                elif n == 3:
                    log("yield ... (more text chunks)")
                yield item
            DEPTH.reset(tok)
            log(f"<- {name} finished ({n} items yielded)")
        return gen

    if inspect.iscoroutinefunction(fn):
        @functools.wraps(fn)
        async def co(*a, **k):
            log(f"-> {name}({short(pick(a, k))})")
            tok = DEPTH.set(DEPTH.get() + 1)
            out = await fn(*a, **k)
            DEPTH.reset(tok)
            log(f"<- {name} returned {short(out, 300)}")
            return out
        return co

    @functools.wraps(fn)
    def sync(*a, **k):
        log(f"-> {name}({short(pick(a, k))})")
        tok = DEPTH.set(DEPTH.get() + 1)
        out = fn(*a, **k)
        DEPTH.reset(tok)
        log(f"<- {name} returned {short(out, 300)}")
        return out
    return sync


def main():
    prompt = sys.argv[1] if len(sys.argv) > 1 else "Explain the difference between precision and recall."
    models = server.settings.candidates
    c = server.client

    # wrap the model client (where the network call would happen)
    c.stream_chat = trace(f"{type(c).__name__}.stream_chat", c.stream_chat,
                          lambda a, k: {"model": a[0], "messages": a[1], "max_tokens": a[2]})
    c.complete = trace(f"{type(c).__name__}.complete", c.complete,
                       lambda a, k: {"model": a[0], "prompt_chars": len(a[1][-1]["content"]), "max_tokens": a[2]})
    # wrap the pipeline
    compare._call_one = trace("compare._call_one", compare._call_one, lambda a, k: {"model": a[1], "prompt": a[2]})
    compare.judge = trace("compare.judge", compare.judge, lambda a, k: {"answers_from": list(a[2])})
    compare.merge = trace("compare.merge", compare.merge, lambda a, k: {"answers_from": list(a[2])})
    server.run_compare = trace("compare.run_compare", compare.run_compare,
                               lambda a, k: {"prompt": a[1], "models": a[2], "judge": a[4], "merge": a[5]})
    st = server.store
    st.save_run = trace("store.save_run", st.save_run, lambda a, k: {"models": list(a[0].results), "judge_model": a[1]})
    st.vote = trace("store.vote", st.vote, lambda a, k: {"run_id": a[0], "best_model": a[1]})
    st.stats = trace("store.stats", st.stats, lambda a, k: {})

    http = TestClient(server.app)
    print(f"\n=== 1. Page load: GET /api/config  (mode: {'stand-in' if server.settings.mock else 'DigitalOcean'})")
    print("   ", short(http.get("/api/config").json(), 300))

    print("\n=== 2. Click Compare: POST /api/compare")
    body = {"prompt": prompt, "models": models, "judge": True, "merge": True}
    print("    request body:", short(body))
    run_id = None
    with http.stream("POST", "/api/compare", json=body) as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                if ev["type"] == "end":
                    run_id = ev["run_id"]
                    print("    SSE to browser:", short(ev))

    print("\n=== 3. Click 'This one's best': POST /api/vote")
    print("   ", http.post("/api/vote", json={"run_id": run_id, "best_model": models[0]}).json())

    print("\n=== 4. Stats panel refresh: GET /api/stats")
    print("   ", short(http.get("/api/stats").json(), 400))


if __name__ == "__main__":
    main()
