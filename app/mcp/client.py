"""MCP Client：與自建 MCP server 溝通（stdio 子行程 / Streamable HTTP / in-process）。"""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from app.config import ROOT


class MCPClientError(RuntimeError):
    pass


class _StdioTransport:
    def __init__(self, env_db: Path | None):
        env = dict(os.environ)
        if env_db:
            env["MCP_DB"] = str(env_db)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "mcp_server", "--stdio"], cwd=str(ROOT), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
        )
        self._lock = threading.Lock()

    def send(self, msg: dict) -> dict | None:
        with self._lock:
            assert self.proc.stdin and self.proc.stdout
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            if "id" not in msg:
                return None
            line = self.proc.stdout.readline()
            if not line:
                raise MCPClientError("MCP server 已結束")
            return json.loads(line)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()


class _HttpTransport:
    def __init__(self, url: str):
        import httpx

        self.url = url
        self.client = httpx.Client(timeout=30, headers={"Accept": "application/json, text/event-stream"})

    def send(self, msg: dict) -> dict | None:
        r = self.client.post(self.url, json=msg)
        if r.status_code == 202:
            return None
        r.raise_for_status()
        return r.json()

    def close(self) -> None:
        self.client.close()


class _InProcessTransport:
    def __init__(self, db: Path | None):
        from mcp_server.server import CSMCPServer

        self.server = CSMCPServer(db)

    def send(self, msg: dict) -> dict | None:
        return self.server.handle(json.loads(json.dumps(msg)))

    def close(self) -> None:
        pass


class MCPClient:
    def __init__(self, transport: str = "stdio", url: str = "", db_path: Path | None = None):
        if transport == "http":
            self.t = _HttpTransport(url)
        elif transport == "inprocess":
            self.t = _InProcessTransport(db_path)
        else:
            self.t = _StdioTransport(db_path)
        self._ids = itertools.count(1)
        init = self.request("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "cs-agent-platform", "version": "1.0.0"}})
        self.server_info = init.get("serverInfo", {})
        self.t.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools = {t["name"]: t for t in self.request("tools/list", {})["tools"]}

    def request(self, method: str, params: dict) -> dict:
        resp = self.t.send({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params})
        if resp is None:
            raise MCPClientError("no response")
        if "error" in resp:
            raise MCPClientError(resp["error"]["message"])
        return resp["result"]

    def call_tool(self, name: str, arguments: dict) -> dict:
        res = self.request("tools/call", {"name": name, "arguments": arguments})
        if "structuredContent" in res:
            return res["structuredContent"]
        return json.loads(res["content"][0]["text"])

    def close(self) -> None:
        self.t.close()
