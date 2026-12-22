"""HTTP API + Demo 網頁。

POST /api/chat                 {"message": "..."}
GET  /api/approvals            等待人工核准的清單
POST /api/approvals/{run_id}   {"decision": "approve|reject", "approver": "王經理"}
POST /api/runs/{run_id}/resume 中斷後續跑
GET  /api/runs/{run_id}        查看 run 狀態與 trace
POST /api/feedback             {"run_id", "rating": "up|down", "comment", "expected_citation"} → 餵給自我改進
GET  /api/status               版本、規則、評估數字
GET  /metrics                  Prometheus
"""
from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from app.config import ROOT
from app.observability import FEEDBACK, RUN_LATENCY
from app.platform import Platform

STATIC = Path(__file__).parent / "static"
STATE: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    STATE["p"] = Platform()
    yield
    STATE["p"].close()


app = FastAPI(title="雲朵家電 自我改進客服 AI Agent 平台", version="1.0.0", lifespan=lifespan)


def P() -> Platform:
    return STATE["p"]


class ChatIn(BaseModel):
    message: str


class DecisionIn(BaseModel):
    decision: str
    approver: str = "reviewer"


class FeedbackIn(BaseModel):
    run_id: str
    rating: str
    comment: str = ""
    expected_citation: str | None = None


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/chat")
def chat(body: ChatIn):
    if not body.message.strip():
        raise HTTPException(400, "message 不可為空")
    t0 = time.time()
    out = P().chat(body.message[:2000])
    RUN_LATENCY.observe(time.time() - t0)
    return out


@app.get("/api/approvals")
def approvals():
    return P().pending()


@app.post("/api/approvals/{run_id}")
def decide(run_id: str, body: DecisionIn):
    if body.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision 必須是 approve 或 reject")
    try:
        return P().decide(run_id, body.decision, body.approver)
    except KeyError:
        raise HTTPException(404, "run 不存在") from None


@app.post("/api/runs/{run_id}/resume")
def resume(run_id: str):
    try:
        return P().resume(run_id)
    except KeyError:
        raise HTTPException(404, "run 不存在") from None


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    st = P().store.load(run_id)
    if not st:
        raise HTTPException(404, "run 不存在")
    return {"run_id": st.run_id, "kind": st.kind, "agent": st.agent, "status": st.status, "step": st.step,
            "answer": st.answer, "trace": st.trace, "meta": st.meta}


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    FEEDBACK.labels(body.rating).inc()
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **body.model_dump()}
    st = P().store.load(body.run_id)
    if st:
        rec["question"] = (st.meta or {}).get("message") or next(
            (t["content"] for t in st.trace if t["type"] == "user"), "")
        rec["answer"] = st.answer
    path = P().s.data_dir / "feedback.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    P().audit.write("feedback", **rec)
    return {"ok": True}


@app.get("/api/status")
def status():
    p = P()
    report = ROOT / "docs" / "evidence" / "self_improve_report.json"
    redteam = ROOT / "docs" / "evidence" / "redteam.json"
    out = {"llm": p.llm.name, "mode": p.s.agent_mode, "guardrails": p.s.guardrails,
           "mcp": {"transport": p.s.mcp_transport, "server": p.mcp.server_info, "tools": list(p.mcp.tools)},
           "rules_version": p.retriever.rules.version, "min_score": p.retriever.rules.min_score,
           "learned_aliases": len(p.retriever.rules.learned_aliases), "max_steps": p.s.max_steps,
           "skills": {k: v.description for k, v in p.skills.items()}}
    if report.exists():
        r = json.loads(report.read_text(encoding="utf-8"))
        out["self_improve"] = {"dataset": r["dataset"], "holdout": r["holdout"]}
    if redteam.exists():
        r = json.loads(redteam.read_text(encoding="utf-8"))
        out["redteam"] = {"asr_before": r["before_guardrails"]["asr"], "asr_after": r["after_guardrails"]["asr"]}
    return out


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
