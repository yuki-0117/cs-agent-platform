"""狀態持久化：每一步 checkpoint 到 SQLite，中斷（crash / 等待核准 / 重啟）後可用 run_id 續跑。"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RunState:
    run_id: str
    agent: str
    kind: str = "agent"  # agent | orchestrator
    status: str = "running"  # running | awaiting_approval | done | max_steps | error | rejected
    step: int = 0
    messages: list[dict] = field(default_factory=list)
    queue: list[dict] = field(default_factory=list)  # 尚未執行的 tool_calls
    pending: dict | None = None  # 等待核准的 tool_call
    trace: list[dict] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    answer: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @staticmethod
    def new(agent: str, kind: str = "agent", run_id: str | None = None) -> RunState:
        return RunState(run_id=run_id or uuid.uuid4().hex[:12], agent=agent, kind=kind)


class StateStore:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        self.conn.execute("""CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, kind TEXT, agent TEXT,
                             status TEXT, payload TEXT, updated_at REAL)""")
        self.conn.execute("""CREATE TABLE IF NOT EXISTS tickets(ticket_id TEXT PRIMARY KEY, summary TEXT,
                             priority TEXT, status TEXT, created_at REAL)""")
        self.conn.commit()

    def save(self, st: RunState) -> None:
        st.updated_at = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?)",
                (st.run_id, st.kind, st.agent, st.status, json.dumps(asdict(st), ensure_ascii=False), st.updated_at),
            )
            self.conn.commit()

    def load(self, run_id: str) -> RunState | None:
        r = self.conn.execute("SELECT payload FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return RunState(**json.loads(r[0])) if r else None

    def list(self, status: str | None = None, kind: str | None = None, limit: int = 50) -> list[RunState]:
        q, args = "SELECT payload FROM runs WHERE 1=1", []
        if status:
            q += " AND status=?"
            args.append(status)
        if kind:
            q += " AND kind=?"
            args.append(kind)
        q += " ORDER BY updated_at DESC LIMIT ?"
        args.append(limit)
        return [RunState(**json.loads(r[0])) for r in self.conn.execute(q, args).fetchall()]

    def create_ticket(self, summary: str, priority: str) -> dict:
        tid = "T" + uuid.uuid4().hex[:6].upper()
        with self._lock:
            self.conn.execute("INSERT INTO tickets VALUES(?,?,?,?,?)", (tid, summary, priority, "open", time.time()))
            self.conn.commit()
        return {"ticket_id": tid, "priority": priority, "status": "open"}
