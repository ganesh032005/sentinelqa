import io
import time
import zipfile

from fastapi.testclient import TestClient


def _zip(root):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for p in root.rglob("*.py"):
            zf.write(p, p.relative_to(root))
    return buf.getvalue()


def test_api_flow(demo_root, monkeypatch):
    from sentinelqa import api
    c = TestClient(api.app)
    assert c.get("/api/health").json()["status"] == "ok"
    p = c.post("/api/projects/upload", files={"file": ("demo.zip", _zip(demo_root), "application/zip")}).json()
    a = c.post(f"/api/projects/{p['id']}/analyses", json={"llm_provider": "offline", "allow_execution": False}).json()
    for _ in range(120):
        s = c.get(f"/api/analyses/{a['id']}").json()
        if s["status"] not in ("queued", "running"):
            break
        time.sleep(0.25)
    assert s["status"] == "awaiting_permission"
    r = c.get(f"/api/analyses/{a['id']}/report").json()
    assert r["execution"]["status"] == "awaiting_permission"
    fb = c.post("/api/feedback", json={"rule_id": "SQA028", "verdict": "false_positive"}).json()
    assert fb["samples"] == 1
    assert any(e["action"] == "analysis.requested" for e in c.get("/api/audit").json())


def test_api_token_enforced(monkeypatch):
    from sentinelqa import api
    from sentinelqa.config import settings
    monkeypatch.setattr(settings, "api_token", "s3cret")
    c = TestClient(api.app)
    assert c.get("/api/projects").status_code == 401
    assert c.get("/api/projects", headers={"X-API-Key": "s3cret"}).status_code == 200


def test_exec_token_gates_execution(demo_root, monkeypatch):
    from sentinelqa import api
    from sentinelqa.config import settings
    monkeypatch.setattr(settings, "exec_token", "run-key")
    c = TestClient(api.app)
    p = c.post("/api/projects/upload", files={"file": ("demo.zip", _zip(demo_root), "application/zip")}).json()
    body = {"llm_provider": "offline", "allow_execution": True}
    assert c.post(f"/api/projects/{p['id']}/analyses", json=body).status_code == 403
    assert c.post(f"/api/projects/{p['id']}/analyses", json=body,
                  headers={"X-Exec-Token": "run-key"}).status_code == 202
