import asyncio

import pytest

from app.compare import CompareResult, judge, run_compare
from app.config import Settings
from app.providers import Delta, MockClient, Usage
from app.store import Store

MODELS = ["m-alpha", "m-beta", "m-gamma"]


def settings(**kw):
    s = Settings(api_key="", candidates=MODELS, judge_model="judge-x", merge_model="judge-x")
    for k, v in kw.items():
        setattr(s, k, v)
    return s


async def collect(gen):
    return [e async for e in gen]


def test_fanout_all_models_return():
    client = MockClient(MODELS + ["judge-x"], speed=0.05)
    res = CompareResult(prompt="hi")
    evs = asyncio.run(collect(run_compare(client, "hi", MODELS, settings(), True, True, res)))
    assert {e["model"] for e in evs if e["type"] == "done"} == set(MODELS)
    assert set(res.scores) == set(MODELS)
    assert res.merged
    # judge and merge come after every model finished
    types = [e["type"] for e in evs]
    assert types.index("judge") > max(i for i, t in enumerate(types) if t == "done")


def test_one_failure_does_not_sink_others():
    client = MockClient(MODELS + ["judge-x"], fail_models={"m-beta"}, speed=0.05)
    res = CompareResult(prompt="hi")
    evs = asyncio.run(collect(run_compare(client, "hi", MODELS, settings(), True, False, res)))
    errs = [e for e in evs if e["type"] == "error"]
    assert [e["model"] for e in errs] == ["m-beta"]
    assert set(res.scores) == {"m-alpha", "m-gamma"}  # failed model is not judged


def test_unknown_model_id_errors_like_the_real_api():
    client = MockClient(MODELS + ["judge-x"], speed=0.05)
    res = CompareResult(prompt="hi")
    evs = asyncio.run(collect(run_compare(client, "hi", ["m-alpha", "nope"], settings(), False, False, res)))
    errs = [e for e in evs if e["type"] == "error"]
    assert [e["model"] for e in errs] == ["nope"]
    assert res.results["m-alpha"].ok


class SlowClient(MockClient):
    async def stream_chat(self, model, messages, max_tokens):
        yield Delta("partial ")
        await asyncio.sleep(5)
        yield Usage(1, 1)


def test_timeout_keeps_partial_text():
    client = SlowClient(MODELS)
    res = CompareResult(prompt="hi")
    asyncio.run(collect(run_compare(client, "hi", ["m-alpha"], settings(timeout_s=0.2), False, False, res)))
    r = res.results["m-alpha"]
    assert not r.ok and "timed out" in r.error and r.text == "partial "


def test_judge_maps_shuffled_labels_back_to_models():
    client = MockClient(MODELS + ["judge-x"], speed=0.01)
    answers = {m: f"answer from {m}" for m in MODELS}
    for seed in range(5):
        scores, _ = asyncio.run(judge(client, "q", answers, settings(), seed=seed))
        assert set(scores) == set(MODELS)
    # same answer text -> same score regardless of where it was shuffled to
    s1, _ = asyncio.run(judge(client, "q", answers, settings(), seed=1))
    s2, _ = asyncio.run(judge(client, "q", answers, settings(), seed=2))
    assert s1 == s2


def test_store_vote_and_agreement():
    client = MockClient(MODELS + ["judge-x"], speed=0.01)
    res = CompareResult(prompt="hi")
    asyncio.run(collect(run_compare(client, "hi", MODELS, settings(), True, False, res)))
    st = Store(":memory:")
    run_id = st.save_run(res, "judge-x")
    top = sorted(res.scores, key=lambda m: (-res.scores[m]["score"], m))[0]
    assert st.vote(run_id, top)
    assert not st.vote(run_id, "not-a-model")
    stats = st.stats()
    assert stats["votes"] == 1 and stats["judge_human_agreement"] == 1.0
    per = stats["models"]
    assert set(per) == set(MODELS)
    assert per[top]["wins"] == 1 and per[top]["judge_top"] == 1
    assert all(per[m]["runs"] == 1 and per[m]["avg_latency_ms"] > 0 for m in MODELS)
    st.reset()
    assert st.stats()["runs"] == 0 and st.stats()["votes"] == 0
