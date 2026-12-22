"""加分：Multi-Agent（Orchestrator + Workers + Agent Skills）與狀態持久化續跑。"""
import pytest

from app.multiagent.skills import load_skills
from app.platform import Platform


def test_skills_loaded_with_frontmatter(settings):
    skills = load_skills(settings.skills_dir)
    assert {"cs-orchestrator", "cs-knowledge", "cs-orders", "cs-escalation"} <= set(skills)
    assert skills["cs-orders"].allowed_tools == ["get_order", "create_refund", "cancel_order"]


def test_workers_only_get_their_skill_tools(platform):
    w = platform.engine.workers
    assert set(w["knowledge"].tools.tools) == {"search_kb"}
    assert set(w["escalation"].tools.tools) == {"create_ticket"}
    assert "search_kb" not in w["orders"].tools.tools


def test_orchestrator_routes_to_two_workers_and_waits_for_approval(platform):
    out = platform.chat("我的訂單 CH240002 想退貨，手機末四碼 5678，退貨規定是什麼？")
    assert out["plan"] == ["knowledge", "orders"]
    assert out["status"] == "awaiting_approval" and out["pending"]["tool"] == "create_refund"
    assert platform.pending()[0]["run_id"] == out["run_id"]
    done = platform.decide(out["run_id"], "approve", "王經理")
    assert done["status"] == "done"
    assert "退款申請已建立" in done["answer"] and "refund_policy.md#猶豫期退貨" in done["citations"]
    assert platform.pending() == []


def test_escalation_worker(platform):
    out = platform.chat("我要客訴，太扯了")
    assert out["plan"] == ["escalation"] and "工單" in out["answer"] and "4 小時" in out["answer"]


class SimulatedCrash(BaseException):
    pass


def test_resume_after_crash_with_new_process_state(settings):
    p1 = Platform(settings)
    orig = p1.tools.tools["get_order"].fn
    p1.tools.tools["get_order"].fn = lambda a, c: (_ for _ in ()).throw(SimulatedCrash())
    with pytest.raises(SimulatedCrash):
        p1.chat("我的訂單 CH240001 想退貨，手機末四碼 5678，退貨規定是什麼？")
    run = p1.store.list(kind="orchestrator", status="running")[0]
    assert [r["worker"] for r in run.meta["results"]] == ["knowledge"]
    p1.tools.tools["get_order"].fn = orig
    p1.close()

    p2 = Platform(settings)  # 模擬重啟：全新實例，只靠 SQLite checkpoint
    out = p2.resume(run.run_id)
    assert out["status"] == "awaiting_approval"
    out = p2.decide(run.run_id, "approve", "boss")
    assert out["status"] == "done" and "退款申請已建立" in out["answer"]
    p2.close()


def test_awaiting_approval_survives_restart(settings):
    p1 = Platform(settings)
    rid = p1.chat("訂單 CH240005 幫我取消，末四碼 7666")["run_id"]
    p1.close()
    p2 = Platform(settings)
    assert p2.pending()[0]["tool"] == "cancel_order"
    assert "已成功取消" in p2.decide(rid, "approve", "boss")["answer"]
    p2.close()


def test_single_agent_mode(settings):
    settings.agent_mode = "single"
    p = Platform(settings)
    out = p.chat("可以分期付款嗎？")
    assert out["status"] == "done" and "3,000" in out["answer"]
    p.close()
