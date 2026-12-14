"""End-to-end API test: auth, ownership, demo provisioning, investigation lifecycle, report, PDF, uploads."""
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _register(client, email):
    r = client.post("/api/auth/register", json={"email": email, "full_name": "Test User", "password": "secret123"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_auth_flow(client):
    assert client.get("/api/auth/me").status_code == 401
    h = _register(client, "alice@example.com")
    assert client.post("/api/auth/register", json={"email": "alice@example.com", "full_name": "A", "password": "secret123"}).status_code in (409, 422)
    assert client.post("/api/auth/register", json={"email": "weak@example.com", "full_name": "Weak", "password": "short"}).status_code == 422
    assert client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "alice@example.com", "password": "secret123"}).status_code == 200
    me = client.get("/api/auth/me", headers=h).json()
    assert me["email"] == "alice@example.com" and "password_hash" not in me
    assert client.put("/api/auth/me", headers=h, json={"full_name": "Alice Doe"}).json()["full_name"] == "Alice Doe"


def test_full_investigation_lifecycle_and_isolation(client):
    h = _register(client, "bob@example.com")
    pipes = client.get("/api/pipelines", headers=h).json()
    assert len(pipes) == 1 and pipes[0]["is_demo"] and "Revenue" in pipes[0]["metrics"]
    pid = pipes[0]["id"]
    g = client.get(f"/api/pipelines/{pid}", headers=h).json()["graph"]
    keys = {n["key"] for n in g["nodes"]}
    assert {"raw_transactions", "stg_transactions", "fct_revenue", "agg_daily_revenue", "revenue_dashboard"} <= keys

    r = client.post("/api/investigations", headers=h, data={
        "title": "Revenue down 35%", "description": "Revenue on the dashboard decreased by 35% compared with yesterday.",
        "pipeline_id": pid, "metric": "Revenue", "period_end": "2026-12-10", "mode": "full"})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    for _ in range(120):
        d = client.get(f"/api/investigations/{iid}", headers=h).json()
        if d["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)
    assert d["status"] == "completed", d.get("error")
    assert [a["status"] for a in d["agents"]] == ["completed"] * 5
    assert d["hypotheses"][0]["asset_key"] == "fct_revenue" and d["hypotheses"][0]["status"] == "supported"
    assert d["queries"] and all(q["validation_status"] == "accepted" for q in d["queries"])
    rep = client.get(f"/api/investigations/{iid}/report", headers=h).json()["report"]
    assert rep["conclusion"] == "confirmed"
    pdf = client.get(f"/api/investigations/{iid}/report.pdf", headers=h)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    with client.stream("GET", f"/api/investigations/{iid}/stream", headers=h) as s:
        body = "".join(s.iter_text())
    assert "event: snapshot" in body and "event: done" in body

    # another user cannot see or delete it
    h2 = _register(client, "eve@example.com")
    assert client.get(f"/api/investigations/{iid}", headers=h2).status_code == 404
    assert client.delete(f"/api/investigations/{iid}", headers=h2).status_code == 404
    assert client.get(f"/api/pipelines/{pid}", headers=h2).status_code == 404
    dash = client.get("/api/dashboard", headers=h).json()
    assert dash["totals"]["completed"] == 1 and dash["categories"][0]["category"] == "filter_change"
    assert client.delete(f"/api/investigations/{iid}", headers=h).status_code == 204
    assert client.get(f"/api/investigations/{iid}", headers=h).status_code == 404


def test_uploads_and_custom_pipeline(client):
    h = _register(client, "carol@example.com")
    p = client.post("/api/pipelines", headers=h, json={"name": "My pipeline", "description": "test"}).json()
    lineage = '{"assets": [{"key": "orders", "asset_type": "source"}, {"key": "daily_orders", "asset_type": "aggregate"}], "edges": [["orders", "daily_orders"]]}'
    files = [("files", ("lineage.json", lineage, "application/json")),
             ("files", ("orders.csv", "order_id,order_date,amount\n1,2026-12-09,10\n2,2026-12-10,12\n", "text/csv")),
             ("files", ("run.log", "2026-12-10 01:00:00 ERROR load of orders failed\n", "text/plain"))]
    r = client.post(f"/api/pipelines/{p['id']}/files", headers=h, files=files)
    assert r.status_code == 201, r.text
    types = {d["filename"]: d["doc_type"] for d in r.json()["documents"]}
    assert types == {"lineage.json": "lineage_manual", "orders.csv": "csv", "run.log": "log"}
    g = client.get(f"/api/pipelines/{p['id']}", headers=h).json()
    assert g["has_warehouse"] and {"orders", "daily_orders"} <= {n["key"] for n in g["graph"]["nodes"]}
    bad = client.post(f"/api/pipelines/{p['id']}/files", headers=h, files=[("files", ("evil.exe", b"MZ", "application/octet-stream"))])
    assert bad.status_code == 422
    ev = client.get(f"/api/evidence?q=failed&pipeline_id={p['id']}", headers=h).json()
    assert [d["filename"] for d in ev["documents"]] == ["run.log"]
    assert client.post(f"/api/pipelines/{p['id']}/edges", headers=h, json={"upstream": "daily_orders", "downstream": "orders_dashboard"}).status_code == 201


def test_settings_never_expose_secrets(client):
    h = _register(client, "dan@example.com")
    s = client.get("/api/settings", headers=h).json()
    assert "api_key" not in str(s).replace("api_key_configured", "")
    assert client.put("/api/settings/llm", headers=h, json={"provider": "ollama", "model": "qwen2.5:3b-instruct",
                                                            "base_url": "javascript:alert(1)"}).status_code == 422
    ok = client.put("/api/settings/llm", headers=h, json={"provider": "none", "model": "x"})
    assert ok.status_code == 200 and ok.json()["llm"]["provider"] == "none"
