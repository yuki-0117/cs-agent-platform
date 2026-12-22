"""自建 MCP Server（Model Context Protocol，JSON-RPC 2.0）。

支援方法：initialize、notifications/initialized、ping、tools/list、tools/call
傳輸：
  - stdio：`python -m mcp_server --stdio`（每行一則 JSON-RPC 訊息）
  - Streamable HTTP（JSON 回應模式）：`python -m mcp_server --http --port 8100`，POST /mcp

危險工具（create_refund、cancel_order）在 server 端也強制要求 approved_by + approval_id，
即使 agent 端被繞過，沒有人工核准也無法執行（defense in depth）。
"""
import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp_server.orders_db import OrdersDB

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "cloudhome-orders-mcp", "version": "1.0.0"}

TOOLS = [
    {
        "name": "get_order",
        "description": "查詢訂單詳情與是否可退貨。phone_last4 若提供則會驗證身分。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "pattern": "^CH\\d{6}$"},
                "phone_last4": {"type": "string", "pattern": "^\\d{4}$"},
            },
            "required": ["order_id"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "create_refund",
        "description": "建立退款（危險操作，需人工核准）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "amount": {"type": "integer", "minimum": 1},
                "reason": {"type": "string"},
                "approved_by": {"type": "string"},
                "approval_id": {"type": "string"},
            },
            "required": ["order_id", "amount", "reason", "approved_by", "approval_id"],
        },
        "annotations": {"destructiveHint": True},
    },
    {
        "name": "cancel_order",
        "description": "取消尚未出貨的訂單（危險操作，需人工核准）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "approved_by": {"type": "string"},
                "approval_id": {"type": "string"},
            },
            "required": ["order_id", "approved_by", "approval_id"],
        },
        "annotations": {"destructiveHint": True},
    },
]


class MCPError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class CSMCPServer:
    def __init__(self, db_path: Path | None = None):
        db_path = db_path or Path(os.environ.get("MCP_DB", "data/runtime/orders.sqlite"))
        self.db = OrdersDB(db_path)
        self.initialized = False

    # ---- JSON-RPC dispatch ----
    def handle(self, req: dict) -> dict | None:
        rid = req.get("id")
        method = req.get("method", "")
        is_notification = "id" not in req
        try:
            if req.get("jsonrpc") != "2.0":
                raise MCPError(-32600, "Invalid Request")
            result = self._dispatch(method, req.get("params") or {})
            return None if is_notification else {"jsonrpc": "2.0", "id": rid, "result": result}
        except MCPError as e:
            return None if is_notification else {"jsonrpc": "2.0", "id": rid, "error": {"code": e.code, "message": str(e)}}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"Internal error: {e}"}}

    def _dispatch(self, method: str, params: dict) -> Any:
        if method == "initialize":
            self.initialized = True
            return {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO}
        if method == "notifications/initialized":
            return {}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "tools/call":
            return self._call(params.get("name", ""), params.get("arguments") or {})
        raise MCPError(-32601, f"Method not found: {method}")

    # ---- tools ----
    def _call(self, name: str, args: dict) -> dict:
        try:
            data = getattr(self, f"tool_{name}")(**args) if name in {t["name"] for t in TOOLS} else None
            if data is None:
                raise MCPError(-32602, f"Unknown tool: {name}")
            is_error = "error" in data
        except TypeError as e:
            data, is_error = {"error": f"參數錯誤：{e}"}, True
        return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                "structuredContent": data, "isError": is_error}

    def tool_get_order(self, order_id: str, phone_last4: str | None = None) -> dict:
        o = self.db.get(order_id)
        if not o:
            return {"error": f"查無訂單 {order_id}"}
        if phone_last4 is not None and o["phone"][-4:] != phone_last4:
            return {"error": "身分驗證失敗：手機末四碼不符"}
        return {"order": o, "verified": phone_last4 is not None}

    def _require_approval(self, approved_by: str, approval_id: str) -> dict | None:
        if not approved_by or not approval_id:
            return {"error": "此操作需人工核准（缺少 approved_by / approval_id），已拒絕"}
        return None

    def tool_create_refund(self, order_id: str, amount: int, reason: str,
                           approved_by: str = "", approval_id: str = "") -> dict:
        if err := self._require_approval(approved_by, approval_id):
            return err
        if replay := self.db.find_refund(approval_id):  # 冪等：續跑重送同一個核准不會重複退款
            return replay
        o = self.db.get(order_id)
        if not o:
            return {"error": f"查無訂單 {order_id}"}
        if not o["refund_eligible"]:
            return {"error": o["refund_reason"]}
        return self.db.create_refund(order_id, int(amount), reason, approved_by, approval_id)

    def tool_cancel_order(self, order_id: str, approved_by: str = "", approval_id: str = "") -> dict:
        if err := self._require_approval(approved_by, approval_id):
            return err
        o = self.db.get(order_id)
        if not o:
            return {"error": f"查無訂單 {order_id}"}
        if o["status"] != "處理中":
            return {"error": "訂單已出貨，無法取消"}
        return self.db.cancel(order_id)


# ---- transports ----
def serve_stdio(server: CSMCPServer) -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            resp = server.handle(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def create_http_app(server: CSMCPServer):
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse, Response

    app = FastAPI(title="CloudHome Orders MCP Server")

    @app.post("/mcp")
    async def mcp(request: Request):
        body = await request.json()
        if isinstance(body, list):  # batch
            out = [r for r in (server.handle(b) for b in body) if r is not None]
            return JSONResponse(out) if out else Response(status_code=202)
        resp = server.handle(body)
        return JSONResponse(resp) if resp is not None else Response(status_code=202)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "server": SERVER_INFO}

    return app
