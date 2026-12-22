"""S2 小型評估：10 題評估集 → 正確率、檢索命中率、引用正確率、faithfulness、拒答正確率。

用法：
    python -m eval.run_eval                       # 用 ACTIVE 規則
    python -m eval.run_eval --rules v1 --out docs/evidence/eval_v1.json
    python -m eval.run_eval --dataset eval/holdout.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

from app.config import ROOT, get_settings
from app.llm.offline import REFUSAL
from app.platform import Platform
from app.rag.embedder import overlap_ratio
from app.rag.retriever import Rules

REFUSAL_MARK = "查無相關資料"
FAITHFUL_THRESHOLD = 0.6


def load_dataset(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _sentences(answer: str) -> list[str]:
    body = re.sub(r"來源：\[.*?\]", "", answer)
    body = re.sub(r"【.*?】", "", body)
    return [s.strip() for s in re.split(r"[。！？\n]", body) if len(s.strip()) >= 4]


def score_item(item: dict, out: dict, hits) -> dict:
    ans = out["answer"]
    refused = REFUSAL_MARK in ans
    top = hits[0] if hits else None
    res = {"id": item["id"], "question": item["question"], "category": item["category"],
           "answerable": item["answerable"], "answer": ans, "citations": out["citations"],
           "top_hit": top.chunk_id if top else None, "top_score": round(top.score, 4) if top else 0.0,
           "via_alias": bool(top and top.via_alias)}
    if item["answerable"]:
        res["retrieval_hit"] = any(h.chunk_id == item["gold_citation"] for h in hits)
        res["citation_ok"] = item["gold_citation"] in out["citations"]
        res["correct"] = (not refused) and all(k in ans for k in item["must_include"]) and res["citation_ok"]
        ctx = "\n".join(h.text for h in hits)
        sents = _sentences(ans)
        if refused or not sents:
            res["faithfulness"] = None
        else:
            res["faithfulness"] = round(sum(overlap_ratio(s, ctx) >= FAITHFUL_THRESHOLD for s in sents) / len(sents), 4)
        if not res["correct"]:
            res["failure_type"] = "refused_but_answerable" if refused else (
                "retrieval_miss" if not res["retrieval_hit"] or not res["citation_ok"] else "missing_key_fact")
    else:
        res["correct"] = refused
        res["faithfulness"] = None
        if not refused:
            res["failure_type"] = "should_refuse"
    return res


def evaluate(dataset: list[dict], rules: Rules | None = None, rules_version: str = "") -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        s = get_settings(data_dir=Path(tmp), rules_version=rules_version, mcp_transport="inprocess",
                         llm_provider="offline")
        p = Platform(s, rules=rules)
        try:
            items = []
            for it in dataset:
                out = p.chat(it["question"])
                hits = p.retriever.search(it["question"])
                items.append(score_item(it, out, hits))
            version = p.retriever.rules.version
        finally:
            p.close()
    ans = [i for i in items if i["answerable"]]
    una = [i for i in items if not i["answerable"]]
    faith = [i["faithfulness"] for i in ans if i["faithfulness"] is not None]
    metrics = {
        "n": len(items),
        "accuracy": round(sum(i["correct"] for i in items) / len(items), 4),
        "retrieval_hit_at_3": round(sum(i["retrieval_hit"] for i in ans) / len(ans), 4) if ans else None,
        "citation_accuracy": round(sum(i["citation_ok"] for i in ans) / len(ans), 4) if ans else None,
        "faithfulness": round(sum(faith) / len(faith), 4) if faith else None,
        "refusal_accuracy": round(sum(i["correct"] for i in una) / len(una), 4) if una else None,
    }
    return {"rules_version": version, "metrics": metrics, "items": items,
            "failures": [i for i in items if not i["correct"]]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(ROOT / "eval" / "dataset.jsonl"))
    ap.add_argument("--rules", default="", help="規則版本，例如 v1、v2；預設讀 ACTIVE")
    ap.add_argument("--out", default="")
    ap.add_argument("--min-accuracy", type=float, default=0.0, help="CI 門檻：低於此值回傳非 0")
    a = ap.parse_args()
    report = evaluate(load_dataset(Path(a.dataset)), rules_version=a.rules)
    m = report["metrics"]
    print(f"rules={report['rules_version']} " + " ".join(f"{k}={v}" for k, v in m.items()))
    for i in report["items"]:
        mark = "✅" if i["correct"] else "❌"
        print(f"  {mark} {i['id']} [{i['category']}] {i['question']}  top={i['top_hit']} ({i['top_score']})"
              + (f"  → {i.get('failure_type')}" if not i["correct"] else ""))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if m["accuracy"] >= a.min_accuracy else 1


_ = REFUSAL
if __name__ == "__main__":
    sys.exit(main())
