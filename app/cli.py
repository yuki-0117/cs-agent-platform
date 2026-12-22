"""命令列工具。

    python -m app.cli chat            # 互動式對話（危險工具會在終端機詢問是否核准）
    python -m app.cli ask "問題"       # 單次提問，輸出 JSON
    python -m app.cli crash-demo      # 狀態持久化示範：執行到一半模擬程式被殺 → 重啟 → 續跑
    python -m app.cli reindex         # 重建向量索引
    python -m app.cli reset           # 清空 runtime 資料（訂單、狀態、索引）
"""
from __future__ import annotations

import json
import shutil
import sys

from app.config import get_settings
from app.platform import Platform


class SimulatedCrash(BaseException):
    """模擬程式被 kill（BaseException，不會被 agent loop 的工具錯誤處理吞掉）。"""


def _print(out: dict) -> None:
    if out["status"] == "awaiting_approval":
        print(f"\n⏳ 等待核准：{out['pending']['tool']} {json.dumps(out['pending']['args'], ensure_ascii=False)}")
    else:
        print(f"\n🤖 {out['answer']}")
        if out["citations"]:
            print("   來源：" + "、".join(out["citations"]))
    print(f"   [run {out['run_id']} ・ {out['status']} ・ {' + '.join(out['plan'])}]")


def cmd_chat() -> None:
    p = Platform()
    print(f"雲朵家電 AI 客服（LLM={p.llm.name}，規則={p.retriever.rules.version}）。輸入 exit 離開。")
    try:
        while True:
            q = input("\n👤 ").strip()
            if q in ("exit", "quit"):
                break
            if not q:
                continue
            out = p.chat(q)
            _print(out)
            while out["status"] == "awaiting_approval":
                d = input("   核准此操作？(y/n) ").strip().lower()
                out = p.decide(out["run_id"], "approve" if d == "y" else "reject", "cli-reviewer")
                _print(out)
    finally:
        p.close()


def cmd_ask(q: str) -> None:
    p = Platform()
    try:
        print(json.dumps(p.chat(q), ensure_ascii=False, indent=2))
    finally:
        p.close()


def cmd_crash_demo() -> None:
    msg = "我的訂單 CH240001 想退貨，手機末四碼 5678，退貨規定是什麼？"
    print(f"① 送出：{msg}")
    p1 = Platform()
    original = p1.tools.tools["get_order"].fn
    state = {"crashed": False}

    def crashing(args, ctx):
        if not state["crashed"]:
            state["crashed"] = True
            raise SimulatedCrash("模擬：程式在呼叫 MCP get_order 時被 kill")
        return original(args, ctx)

    p1.tools.tools["get_order"].fn = crashing
    try:
        p1.chat(msg)
    except SimulatedCrash as e:
        print(f"② 💥 {e}")
    run = p1.store.list(kind="orchestrator", status="running", limit=1)[0]
    done = [r["worker"] for r in run.meta["results"]]
    print(f"   checkpoint：orchestrator run={run.run_id} status={run.status}，已完成 worker={done}，"
          f"進行中 worker run={run.meta['current_run']}")
    p1.close()

    print("③ 重新啟動程式（新的 Platform 實例，記憶體狀態全部消失）→ resume")
    p2 = Platform()
    out = p2.resume(run.run_id)
    _print(out)
    if out["status"] == "awaiting_approval":
        print("④ 主管核准")
        out = p2.decide(out["run_id"], "approve", "crash-demo-reviewer")
        _print(out)
    p2.close()


def cmd_reindex() -> None:
    p = Platform()
    print(f"已建立 {p.retriever.build_index()} 個段落向量")
    p.retriever.sync_aliases()
    p.close()


def cmd_reset() -> None:
    s = get_settings()
    shutil.rmtree(s.data_dir, ignore_errors=True)
    print(f"已清空 {s.data_dir}")


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] == "chat":
        cmd_chat()
    elif args[0] == "ask":
        cmd_ask(" ".join(args[1:]))
    elif args[0] == "crash-demo":
        cmd_crash_demo()
    elif args[0] == "reindex":
        cmd_reindex()
    elif args[0] == "reset":
        cmd_reset()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
