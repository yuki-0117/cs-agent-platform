"""S1：自建 agent loop — 工具呼叫、步數上限、危險工具人工確認、白名單。"""
from app.agent.loop import AgentConfig, AgentLoop
from app.agent.state import StateStore
from app.agent.tools import Tool, ToolRegistry
from app.llm.base import assistant, tool_call
from app.observability import AuditLog


class LoopingLLM:
    """永遠要求再呼叫一次工具的 LLM，用來驗證步數上限。"""
    name = "looping"

    def chat(self, messages, tools):
        return assistant(calls=[tool_call("echo", {"x": len(messages)})])


class ScriptLLM:
    name = "script"

    def __init__(self, script):
        self.script = list(script)

    def chat(self, messages, tools):
        return self.script.pop(0)


def make(tmp_path, llm, tools, max_steps=4):
    reg = ToolRegistry()
    for t in tools:
        reg.add(t)
    return AgentLoop(AgentConfig("t", "sys", max_steps, True), llm, reg,
                     StateStore(tmp_path / "s.sqlite"), AuditLog(tmp_path / "a.jsonl"))


echo = Tool("echo", "echo", {"type": "object", "properties": {}}, lambda a, c: {"echo": a})
danger = Tool("wipe", "dangerous", {"type": "object", "properties": {}}, lambda a, c: {"wiped": True, "by": c.approved_by},
              dangerous=True)


def test_max_steps_enforced(tmp_path):
    loop = make(tmp_path, LoopingLLM(), [echo], max_steps=3)
    res = loop.run("hi")
    assert res.status == "max_steps"
    assert sum(1 for t in res.trace if t["type"] == "llm") == 3


def test_two_tools_then_answer(tmp_path):
    other = Tool("other", "o", {"type": "object", "properties": {}}, lambda a, c: {"ok": 1})
    llm = ScriptLLM([assistant(calls=[tool_call("echo", {}), tool_call("other", {})]), assistant("完成")])
    res = make(tmp_path, llm, [echo, other]).run("hi")
    assert res.status == "done" and res.answer == "完成"
    assert [t["tool"] for t in res.trace if t["type"] == "tool"] == ["echo", "other"]


def test_dangerous_tool_pauses_and_executes_only_after_approval(tmp_path):
    llm = ScriptLLM([assistant(calls=[tool_call("wipe", {})]), assistant("done")])
    loop = make(tmp_path, llm, [danger])
    res = loop.run("wipe it")
    assert res.status == "awaiting_approval" and res.pending["function"]["name"] == "wipe"
    assert not any(t["type"] == "tool" for t in res.trace)  # 尚未執行
    res = loop.resume(res.run_id, "approve", "boss")
    assert res.status == "done"
    tool_steps = [t for t in res.trace if t["type"] == "tool"]
    assert tool_steps[0]["approved_by"] == "boss"


def test_dangerous_tool_rejected(tmp_path):
    llm = ScriptLLM([assistant(calls=[tool_call("wipe", {})]), assistant("ok, not done")])
    loop = make(tmp_path, llm, [danger])
    res = loop.resume(loop.run("wipe").run_id, "reject", "boss")
    assert res.status == "done"
    assert not any(t["type"] == "tool" for t in res.trace)
    assert any(t["type"] == "approval" and t["decision"] == "reject" for t in res.trace)


def test_tool_not_in_allowlist(tmp_path):
    llm = ScriptLLM([assistant(calls=[tool_call("rm_rf", {})]), assistant("fine")])
    res = make(tmp_path, llm, [echo]).run("x")
    assert res.trace[2]["status"] == "denied"


def test_tool_exception_is_fed_back_not_crash(tmp_path):
    boom = Tool("boom", "b", {"type": "object", "properties": {}}, lambda a, c: 1 / 0)
    llm = ScriptLLM([assistant(calls=[tool_call("boom", {})]), assistant("recovered")])
    res = make(tmp_path, llm, [boom]).run("x")
    assert res.status == "done" and res.answer == "recovered"
    assert any(t.get("status") == "exception" for t in res.trace)
