import json

from fastapi.testclient import TestClient

from app import server


def test_page_config_compare_vote():
    c = TestClient(server.app)
    assert c.get("/").status_code == 200
    cfg = c.get("/api/config").json()
    assert cfg["mock"] is True and cfg["defaults"]
    models = cfg["defaults"][:2]
    with c.stream("POST", "/api/compare", json={"prompt": "hello", "models": models, "judge": True, "merge": True}) as r:
        evs = [json.loads(l[6:]) for l in r.iter_lines() if l.startswith("data: ")]
    assert evs[0]["type"] == "start" and evs[-1]["type"] == "end"
    assert {"done", "judge", "merge"} <= {e["type"] for e in evs}
    run_id = evs[-1]["run_id"]
    assert c.post("/api/vote", json={"run_id": run_id, "best_model": models[0]}).status_code == 200
    assert c.post("/api/vote", json={"run_id": run_id, "best_model": "nope"}).status_code == 404
    assert c.get("/api/stats").json()["votes"] >= 1


def test_rejects_empty_prompt():
    c = TestClient(server.app)
    assert c.post("/api/compare", json={"prompt": "", "models": ["x"]}).status_code == 422
