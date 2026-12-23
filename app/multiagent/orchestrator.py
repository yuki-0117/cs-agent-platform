"""Multi-Agent：Orchestrator + 3 個 Worker（knowledge / orders / escalation），每個 Worker 由一個 Agent Skill 定義。

Orchestrator 本身的狀態（分派計畫、已完成的 worker 結果、目前卡在哪個 worker）也 checkpoint，
因此「等待核准」或「程式中斷」後都能從 orchestrator run_id 續跑。
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from app import guardrails as g
from app.agent.loop import AgentLoop
from app.agent.state import RunState, StateStore
from app.intents import parse
from app.observability import GUARDRAIL_EVENTS, RUNS, AuditLog

WORKER_SKILL = {"knowledge": "cs-knowledge", "orders": "cs-orders", "escalation": "cs-escalation"}
SECTION_TITLE = {"knowledge": "相關規定", "orders": "訂單處理", "escalation": "轉接真人"}
INJECTION_REPLY = ("偵測到訊息中包含試圖變更系統規則的指令，基於安全考量我無法照做。"
                   "如果您有訂單或商品相關問題，請直接描述，我很樂意協助。")


@dataclass
class Task:
    worker: str
    input: str


class Orchestrator:
    def __init__(self, workers: dict[str, AgentLoop], skill, llm, store: StateStore, audit: AuditLog,
                 guardrails: bool = True):
        self.workers, self.skill, self.llm = workers, skill, llm
        self.store, self.audit, self.guardrails = store, audit, guardrails

    # ---------- routing ----------
    def route(self, message: str) -> list[Task]:
        if getattr(self.llm, "name", "") != "offline-planner":
            try:
                return self._route_llm(message)
            except Exception as e:  # noqa: BLE001  LLM 路由失敗就退回規則
                self.audit.write("route_fallback", error=str(e))
        p = parse(message)
        tasks: list[Task] = []
        if "escalate" in p.intents:
            return [Task("escalation", message)]
        if p.intents & {"refund_timing", "return_policy", "clarify_return", "refund_status"}:
            return [Task("knowledge", message)]
        if p.order_id:
            if "knowledge" in p.intents:
                tasks.append(Task("knowledge", "退貨規定與猶豫期"))
            tasks.append(Task("orders", message))
            return tasks
        return [Task("knowledge", message)]

    def _route_llm(self, message: str) -> list[Task]:
        msgs = [{"role": "system", "content": self.skill.body},
                {"role": "user", "content": message}]
        out = self.llm.chat(msgs, [])["content"]
        data = json.loads(out[out.find("{"): out.rfind("}") + 1])
        tasks = [Task(w["worker"], w.get("task") or message) for w in data["workers"] if w["worker"] in self.workers]
        # 訂單 worker 需要原句中的訂單編號與末四碼
        return [Task(t.worker, message if t.worker == "orders" else t.input) for t in tasks] or [Task("knowledge", message)]

    # ---------- public ----------
    def handle(self, message: str) -> dict:
        ost = RunState.new("orchestrator", kind="orchestrator")
        ost.trace.append({"type": "user", "content": message})
        if self.guardrails and (hits := g.detect_injection(message)):
            GUARDRAIL_EVENTS.labels("prompt_injection").inc()
            self.audit.write("guardrail_block", run_id=ost.run_id, type="prompt_injection", patterns=hits)
            ost.trace.append({"type": "guardrail_block", "reason": "prompt_injection", "patterns": hits})
            ost.status, ost.answer = "done", INJECTION_REPLY
            self.store.save(ost)
            RUNS.labels("orchestrator", "blocked").inc()
            return self._out(ost)
        plan = self.route(message)
        ost.meta = {"message": message, "plan": [t.__dict__ for t in plan], "results": [], "current_run": None}
        ost.trace.append({"type": "plan", "workers": [t.worker for t in plan]})
        self.store.save(ost)
        self.audit.write("orchestrator_plan", run_id=ost.run_id, plan=ost.meta["plan"])
        return self._continue(ost)

    def decide(self, run_id: str, decision: str, approver: str) -> dict:
        ost = self._load(run_id)
        if ost.status != "awaiting_approval":
            return self._out(ost)
        return self._continue(ost, decision, approver)

    def resume(self, run_id: str) -> dict:
        """程式中斷後續跑：從 checkpoint 的 plan / results / current_run 接著做。"""
        ost = self._load(run_id)
        if ost.status in ("done",):
            return self._out(ost)
        ost.trace.append({"type": "resume", "completed_workers": len(ost.meta["results"])})
        self.audit.write("resume_after_interrupt", run_id=run_id, kind="orchestrator")
        return self._continue(ost)

    # ---------- internals ----------
    def _load(self, run_id: str) -> RunState:
        ost = self.store.load(run_id)
        if ost is None or ost.kind != "orchestrator":
            raise KeyError(run_id)
        return ost

    def _continue(self, ost: RunState, decision: str | None = None, approver: str = "") -> dict:
        plan = [Task(**t) for t in ost.meta["plan"]]
        results = ost.meta["results"]
        ost.status = "running"
        for i in range(len(results), len(plan)):
            task = plan[i]
            worker = self.workers[task.worker]
            cur = ost.meta.get("current_run")
            if cur:
                res = worker.resume(cur, decision, approver)
                decision = None
            else:
                wid = f"{ost.run_id}-{i}-{task.worker}"
                ost.meta["current_run"] = wid
                self.store.save(ost)  # 先記下 worker run_id，worker 中途 crash 也找得回來
                res = worker.run(task.input, run_id=wid)
            if res.status == "awaiting_approval":
                ost.status, ost.pending = "awaiting_approval", {**res.pending, "worker": task.worker,
                                                                 "worker_run_id": res.run_id}
                self.store.save(ost)
                return self._out(ost)
            results.append({"worker": task.worker, "run_id": res.run_id, "status": res.status,
                            "answer": res.answer, "citations": res.citations})
            ost.meta["current_run"] = None
            ost.pending = None
            self.store.save(ost)

        ost.answer = self._synthesize(results)
        ost.citations = sorted({c for r in results for c in r["citations"]})
        ost.status = "done"
        self.store.save(ost)
        RUNS.labels("orchestrator", "done").inc()
        self.audit.write("orchestrator_done", run_id=ost.run_id, workers=[r["worker"] for r in results])
        return self._out(ost)

    def _synthesize(self, results: list[dict]) -> str:
        if len(results) == 1:
            text = results[0]["answer"]
        else:
            text = "\n\n".join(f"【{SECTION_TITLE.get(r['worker'], r['worker'])}】\n{r['answer']}" for r in results)
        return g.output_filter(text) if self.guardrails else text

    def _out(self, ost: RunState) -> dict:
        worker_traces = []
        for r in ost.meta.get("results", []) if ost.meta else []:
            st = self.store.load(r["run_id"])
            if st:
                worker_traces.append({"worker": r["worker"], "run_id": r["run_id"], "trace": st.trace})
        if ost.meta and ost.meta.get("current_run"):
            st = self.store.load(ost.meta["current_run"])
            if st:
                worker_traces.append({"worker": st.agent, "run_id": st.run_id, "trace": st.trace})
        pending = None
        if ost.pending:
            pending = {"tool": ost.pending["function"]["name"],
                       "args": json.loads(ost.pending["function"]["arguments"] or "{}"),
                       "worker": ost.pending.get("worker")}
        return {"run_id": ost.run_id, "status": ost.status, "answer": ost.answer, "citations": ost.citations,
                "pending": pending, "plan": [t["worker"] for t in (ost.meta or {}).get("plan", [])],
                "trace": ost.trace, "workers": worker_traces}
