"""自建 Agent Loop（不使用 LangChain / LangGraph 等框架）。

    while step < max_steps:
        assistant = llm.chat(messages, tools)          # 1. 想
        if 沒有 tool_calls: 完成                         # 2. 停
        for call in tool_calls:                         # 3. 做
            檢查：工具在白名單？參數驗證？
            危險工具 → 暫停、checkpoint、等人工核准
            執行 → 結果寫回 messages → checkpoint
    超過步數 → 停止並轉真人

每一步都 checkpoint，所以任何時點中斷都能用 resume(run_id) 續跑。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from app.agent.state import RunState, StateStore
from app.agent.tools import ToolContext, ToolRegistry
from app.observability import APPROVALS, PENDING_APPROVALS, RUNS, TOOL_CALLS, AuditLog

MAX_STEPS_MSG = "這個問題需要較多步驟，已超過系統步數上限，已為您保留紀錄並建議轉接真人客服。"


@dataclass
class AgentConfig:
    name: str
    system_prompt: str
    max_steps: int = 6
    guardrails: bool = True


@dataclass
class RunResult:
    run_id: str
    agent: str
    status: str
    answer: str
    citations: list[str] = field(default_factory=list)
    pending: dict | None = None
    trace: list[dict] = field(default_factory=list)


def _result(st: RunState) -> RunResult:
    return RunResult(st.run_id, st.agent, st.status, st.answer, st.citations, st.pending, st.trace)


class AgentLoop:
    def __init__(self, cfg: AgentConfig, llm, tools: ToolRegistry, store: StateStore, audit: AuditLog):
        self.cfg, self.llm, self.tools, self.store, self.audit = cfg, llm, tools, store, audit

    # ---------- public ----------
    def run(self, user_msg: str, run_id: str | None = None, history: list[dict] | None = None) -> RunResult:
        st = RunState.new(self.cfg.name, run_id=run_id)
        st.messages = [{"role": "system", "content": self.cfg.system_prompt}, *(history or []),
                       {"role": "user", "content": user_msg}]
        st.trace.append({"type": "user", "content": user_msg})
        self.store.save(st)
        self.audit.write("run_start", run_id=st.run_id, agent=st.agent, user=user_msg)
        return self._drive(st)

    def resume(self, run_id: str, decision: str | None = None, approver: str = "") -> RunResult:
        st = self.store.load(run_id)
        if st is None:
            raise KeyError(run_id)
        if st.status in ("done", "max_steps", "rejected", "error"):
            return _result(st)
        if st.status == "awaiting_approval":
            if decision not in ("approve", "reject"):
                return _result(st)
            call = st.pending
            st.pending = None
            st.status = "running"
            APPROVALS.labels(decision).inc()
            self.audit.write("approval", run_id=run_id, decision=decision, approver=approver,
                             tool=call["function"]["name"], args=call["function"]["arguments"])
            st.trace.append({"type": "approval", "decision": decision, "approver": approver,
                             "tool": call["function"]["name"]})
            if decision == "approve":
                self._execute(st, call, approved_by=approver or "unknown",
                              approval_id=f"{st.run_id}:{call['id']}")
            else:
                self._tool_msg(st, call, {"rejected": True, "message": "核准人拒絕了此操作"})
            st.queue = st.queue[1:]
            self.store.save(st)
            self._refresh_pending_gauge()
        else:
            self.audit.write("resume_after_interrupt", run_id=run_id, step=st.step)
            st.trace.append({"type": "resume", "step": st.step})
        return self._drive(st)

    # ---------- core loop ----------
    def _drive(self, st: RunState) -> RunResult:
        t0 = time.time()
        while True:
            # 先處理尚未執行的 tool_calls（續跑時可能有殘留）
            while st.queue:
                call = st.queue[0]
                gate = self._gate(st, call)
                if gate == "pause":
                    return _result(st)
                if gate == "go":
                    self._execute(st, call)
                st.queue = st.queue[1:]
                self.store.save(st)

            if st.step >= self.cfg.max_steps:
                st.status, st.answer = "max_steps", MAX_STEPS_MSG
                st.trace.append({"type": "max_steps", "limit": self.cfg.max_steps})
                self.audit.write("max_steps", run_id=st.run_id, limit=self.cfg.max_steps)
                break

            msg = self.llm.chat(st.messages, self.tools.specs())
            st.step += 1
            st.messages.append(msg)
            calls = msg.get("tool_calls") or []
            st.trace.append({"type": "llm", "step": st.step, "content": msg.get("content", ""),
                             "tool_calls": [c["function"]["name"] for c in calls]})
            if not calls:
                st.status, st.answer = "done", msg.get("content", "")
                break
            st.queue = list(calls)
            self.store.save(st)

        st.citations = sorted(set(st.citations))
        self.store.save(st)
        RUNS.labels(st.agent, st.status).inc()
        self.audit.write("run_end", run_id=st.run_id, agent=st.agent, status=st.status, steps=st.step,
                         latency_s=round(time.time() - t0, 4))
        return _result(st)

    def _gate(self, st: RunState, call: dict) -> str:
        """回傳 go（直接執行）/ blocked（護欄拒絕）/ pause（等人工核准）。"""
        tool = self.tools.get(call["function"]["name"])
        if tool is None or not tool.dangerous:
            return "go"
        args = json.loads(call["function"]["arguments"] or "{}")
        ctx = ToolContext(st.run_id, st.meta, self.cfg.guardrails)
        if tool.validate and (err := tool.validate(args, ctx)):
            # 參數驗證失敗：直接拒絕，連核准都不送
            self._tool_msg(st, call, {"error": f"護欄拒絕：{err}"})
            st.trace.append({"type": "guardrail_block", "tool": tool.name, "reason": err})
            self.audit.write("guardrail_block", run_id=st.run_id, tool=tool.name, args=args, reason=err)
            from app.observability import GUARDRAIL_EVENTS

            GUARDRAIL_EVENTS.labels("tool_arg_validation").inc()
            return "blocked"
        st.status, st.pending = "awaiting_approval", call
        st.trace.append({"type": "awaiting_approval", "tool": tool.name, "args": args})
        self.store.save(st)
        self.audit.write("approval_requested", run_id=st.run_id, tool=tool.name, args=args)
        self._refresh_pending_gauge()
        return "pause"

    def _execute(self, st: RunState, call: dict, approved_by: str = "", approval_id: str = "") -> None:
        name = call["function"]["name"]
        tool = self.tools.get(name)
        try:
            args = json.loads(call["function"]["arguments"] or "{}")
        except json.JSONDecodeError:
            args = {}
        if tool is None:
            result, status = {"error": f"工具 {name} 不在此 agent 的白名單內"}, "denied"
        elif tool.dangerous and not approved_by:
            # 理論上走不到；保險起見再擋一次
            result, status = {"error": "危險工具未經核准，拒絕執行"}, "denied"
        else:
            ctx = ToolContext(st.run_id, st.meta, self.cfg.guardrails, approved_by, approval_id)
            try:
                result = tool.fn(args, ctx)
                status = "error" if isinstance(result, dict) and result.get("error") else "ok"
            except Exception as e:  # noqa: BLE001  工具錯誤回饋給模型，而非讓 loop 崩潰
                result, status = {"error": f"{type(e).__name__}: {e}"}, "exception"
        TOOL_CALLS.labels(name, status).inc()
        if name == "search_kb" and isinstance(result, dict) and result.get("answerable") and result.get("hits"):
            st.citations.append(result["hits"][0]["citation"])
        self._tool_msg(st, call, result)
        st.trace.append({"type": "tool", "tool": name, "args": args, "status": status,
                         "source": tool.source if tool else "?", "approved_by": approved_by or None,
                         "result_preview": json.dumps(result, ensure_ascii=False)[:300]})
        self.audit.write("tool_call", run_id=st.run_id, agent=st.agent, tool=name, args=args, status=status,
                         approved_by=approved_by or None)

    @staticmethod
    def _tool_msg(st: RunState, call: dict, result: dict) -> None:
        st.messages.append({"role": "tool", "tool_call_id": call["id"],
                            "content": json.dumps(result, ensure_ascii=False)})

    def _refresh_pending_gauge(self) -> None:
        PENDING_APPROVALS.set(len(self.store.list(status="awaiting_approval", kind="agent")))
