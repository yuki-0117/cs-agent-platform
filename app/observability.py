"""監測與稽核：Prometheus 指標 + JSONL 稽核紀錄（每次工具呼叫、核准、護欄事件都留痕）。"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from prometheus_client import Counter, Gauge, Histogram

RUNS = Counter("cs_agent_runs_total", "Agent runs", ["agent", "status"])
TOOL_CALLS = Counter("cs_agent_tool_calls_total", "Tool calls", ["tool", "status"])
GUARDRAIL_EVENTS = Counter("cs_agent_guardrail_events_total", "Guardrail events", ["type"])
APPROVALS = Counter("cs_agent_approvals_total", "Approval decisions", ["decision"])
PENDING_APPROVALS = Gauge("cs_agent_pending_approvals", "Runs waiting for human approval")
RUN_LATENCY = Histogram(
    "cs_agent_run_latency_seconds", "End-to-end latency per chat request",
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
RETRIEVAL_SCORE = Histogram(
    "cs_agent_retrieval_top_score", "Top-1 retrieval similarity",
    buckets=(0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0),
)
FEEDBACK = Counter("cs_agent_feedback_total", "User feedback", ["rating"])


class AuditLog:
    """Append-only JSONL。治理文件中『留下哪些紀錄』即指此檔。"""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, event: str, **data: Any) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **data}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
