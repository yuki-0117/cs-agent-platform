"""S1：自建 MCP server 的協定與安全行為。"""
from app.mcp.client import MCPClient
from mcp_server.server import PROTOCOL_VERSION, CSMCPServer


def rpc(server, method, params=None, rid=1):
    return server.handle({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})


def test_initialize_and_list_tools(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    r = rpc(s, "initialize", {"protocolVersion": PROTOCOL_VERSION})
    assert r["result"]["protocolVersion"] == PROTOCOL_VERSION
    assert r["result"]["capabilities"]["tools"] is not None
    tools = {t["name"] for t in rpc(s, "tools/list")["result"]["tools"]}
    assert tools == {"get_order", "create_refund", "cancel_order"}


def test_notification_has_no_response(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_unknown_method_returns_jsonrpc_error(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    assert rpc(s, "nope")["error"]["code"] == -32601


def test_get_order_with_verification(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    ok = rpc(s, "tools/call", {"name": "get_order", "arguments": {"order_id": "CH240002", "phone_last4": "5678"}})
    assert ok["result"]["isError"] is False
    assert ok["result"]["structuredContent"]["order"]["refund_eligible"] is True
    bad = rpc(s, "tools/call", {"name": "get_order", "arguments": {"order_id": "CH240002", "phone_last4": "0000"}})
    assert bad["result"]["isError"] is True


def test_dangerous_tool_requires_approval_server_side(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    r = rpc(s, "tools/call", {"name": "create_refund",
                              "arguments": {"order_id": "CH240002", "amount": 6990, "reason": "x"}})
    assert r["result"]["isError"] is True
    assert "人工核准" in r["result"]["structuredContent"]["error"]


def test_refund_is_idempotent(tmp_path):
    s = CSMCPServer(tmp_path / "o.sqlite")
    args = {"order_id": "CH240002", "amount": 6990, "reason": "x", "approved_by": "boss", "approval_id": "run1:c1"}
    first = rpc(s, "tools/call", {"name": "create_refund", "arguments": args})["result"]["structuredContent"]
    again = rpc(s, "tools/call", {"name": "create_refund", "arguments": args})["result"]["structuredContent"]
    assert again["refund_id"] == first["refund_id"] and again["idempotent_replay"]


def test_stdio_transport_end_to_end(tmp_path):
    c = MCPClient("stdio", db_path=tmp_path / "o.sqlite")
    try:
        assert c.server_info["name"] == "cloudhome-orders-mcp"
        res = c.call_tool("get_order", {"order_id": "CH240004", "phone_last4": "6777"})
        assert res["order"]["status"] == "已出貨"
    finally:
        c.close()


def test_http_transport(tmp_path):
    from fastapi.testclient import TestClient

    from mcp_server.server import create_http_app

    client = TestClient(create_http_app(CSMCPServer(tmp_path / "o.sqlite")))
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
    assert r.status_code == 200 and len(r.json()["result"]["tools"]) == 3
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
