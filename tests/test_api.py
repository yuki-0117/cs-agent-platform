"""API 端到端（demo 用的就是這條路徑）。"""
import importlib

from fastapi.testclient import TestClient


def test_api_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("MCP_TRANSPORT", "inprocess")
    import app.api as api

    importlib.reload(api)
    with TestClient(api.app) as c:
        assert c.get("/healthz").json()["ok"]
        assert "雲朵家電" in c.get("/").text
        s = c.get("/api/status").json()
        assert s["mode"] == "multi" and "get_order" in s["mcp"]["tools"]

        r = c.post("/api/chat", json={"message": "我的訂單 CH240002 想退貨，手機末四碼 5678"}).json()
        assert r["status"] == "awaiting_approval"
        assert c.get("/api/approvals").json()[0]["tool"] == "create_refund"
        done = c.post(f"/api/approvals/{r['run_id']}", json={"decision": "approve", "approver": "王經理"}).json()
        assert done["status"] == "done"

        assert c.post("/api/feedback", json={"run_id": r["run_id"], "rating": "up"}).json()["ok"]
        assert c.get(f"/api/runs/{r['run_id']}").json()["status"] == "done"
        m = c.get("/metrics").text
        assert "cs_agent_tool_calls_total" in m and "cs_agent_approvals_total" in m
        assert c.post("/api/approvals/nope", json={"decision": "approve"}).status_code == 404
