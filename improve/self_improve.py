"""S3 一次自我改進：評估 → 記錄失敗案例 → 自動產生 Skill 規則修正 → 重跑同一份評估 → 前後數字。

    python -m improve.self_improve --base v1 --new v2 --activate

流程
1. 用 base 規則跑評估集（與 holdout），失敗案例寫入 data/failures/failures.jsonl
2. 分析失敗類型並產生修正提案：
   - retrieval_miss  → learned_aliases：把失敗問句對應到正確段落（類似 FAQ 記憶 / doc2query）
   - should_refuse   → min_score：依「範圍外問題最高分」與「可答問題最低分」計算拒答門檻
   - 門檻會誤殺的低信心正確題 → 一併加入 alias 強化（避免修好 A 壞掉 B）
3. 寫出 skills/cs-knowledge/rules/<new>.yaml（人類可審閱的 diff）
4. 用新規則重跑「同一份」評估 + holdout，輸出前後比較
5. --activate 才會把 ACTIVE 指到新版本（治理：改動需明確啟用）
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import yaml

from app.config import ROOT, get_settings
from app.rag.retriever import Retriever, Rules
from eval.run_eval import evaluate, load_dataset

RULES_DIR = ROOT / "skills" / "cs-knowledge" / "rules"
FAIL_LOG = ROOT / "data" / "failures" / "failures.jsonl"
MARGIN = 0.01


def log_failures(report: dict, phase: str) -> list[dict]:
    FAIL_LOG.parent.mkdir(parents=True, exist_ok=True)
    recs = []
    with FAIL_LOG.open("a", encoding="utf-8") as f:
        for fl in report["failures"]:
            rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "phase": phase, "rules_version": report["rules_version"],
                   **{k: fl.get(k) for k in ("id", "question", "category", "failure_type", "top_hit", "top_score",
                                             "answer")}}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            recs.append(rec)
    return recs


def _top_scores(rules: Rules, dataset: list[dict]) -> dict[str, float]:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        r = Retriever(get_settings(data_dir=Path(tmp)), rules)
        return {it["id"]: (r.search(it["question"])[0].score if r.search(it["question"]) else 0.0) for it in dataset}


def propose(base: Rules, report: dict, dataset: list[dict], new_version: str) -> tuple[Rules, list[dict]]:
    by_id = {it["id"]: it for it in dataset}
    changes: list[dict] = []
    aliases = list(base.learned_aliases)

    # (a) 檢索失敗 → 學 alias
    for fl in report["failures"]:
        it = by_id[fl["id"]]
        if it["answerable"]:
            aliases.append({"question": it["question"], "target": it["gold_citation"], "learned_from": fl["id"],
                            "reason": fl["failure_type"]})
            changes.append({"type": "add_alias", "id": fl["id"], "question": it["question"],
                            "target": it["gold_citation"], "why": f"{fl['failure_type']}：檢索到 {fl['top_hit']}"})

    cand = Rules(version=new_version, min_score=base.min_score, alias_min_sim=base.alias_min_sim,
                 synonyms=dict(base.synonyms), learned_aliases=aliases)
    scores = _top_scores(cand, dataset)

    # (b) 範圍外問題被亂答 → 設拒答門檻
    una = [scores[i["id"]] for i in dataset if not i["answerable"]]
    if any(f["failure_type"] == "should_refuse" for f in report["failures"]) and una:
        u_max = max(una)
        # 門檻以下的可答題（目前答對但信心低）先強化，避免被門檻誤殺
        for it in dataset:
            if it["answerable"] and scores[it["id"]] <= u_max + MARGIN and not any(
                    a["question"] == it["question"] for a in aliases):
                aliases.append({"question": it["question"], "target": it["gold_citation"], "learned_from": it["id"],
                                "reason": "low_confidence_correct"})
                changes.append({"type": "add_alias", "id": it["id"], "question": it["question"],
                                "target": it["gold_citation"],
                                "why": f"低信心正確（{scores[it['id']]:.3f} ≤ 範圍外最高 {u_max:.3f}），避免門檻誤殺"})
        cand = Rules(version=new_version, min_score=base.min_score, alias_min_sim=base.alias_min_sim,
                 synonyms=dict(base.synonyms), learned_aliases=aliases)
        scores = _top_scores(cand, dataset)
        a_min = min(scores[i["id"]] for i in dataset if i["answerable"])
        thr = round((u_max + a_min) / 2, 4) if a_min > u_max else round(u_max + MARGIN, 4)
        changes.append({"type": "set_min_score", "from": base.min_score, "to": thr,
                        "why": f"範圍外最高分 {u_max:.4f}、可答最低分 {a_min:.4f}，取中點"})
        cand.min_score = thr

    cand = guard_regressions(base, report, cand, dataset, changes)
    cand.notes = f"由 improve/self_improve.py 於 {time.strftime('%Y-%m-%d %H:%M')} 根據 {base.version} 的失敗案例自動產生"
    return cand, changes


def guard_regressions(base: Rules, report: dict, cand: Rules, dataset: list[dict], changes: list[dict],
                      max_iter: int = 3) -> Rules:
    """回歸檢查：原本答對、改完答錯的題目 → 撤回造成問題的 alias；仍無法修好就整個不採用該提案。"""
    was_ok = {i["id"] for i in report["items"] if i["correct"]}
    for _ in range(max_iter):
        trial = evaluate(dataset, rules=cand)
        broken = [i for i in trial["items"] if i["id"] in was_ok and not i["correct"]]
        if not broken:
            return cand
        bad_targets = {b["top_hit"] for b in broken}
        keep = [a for a in cand.learned_aliases if a["target"] not in bad_targets or a in base.learned_aliases]
        for a in cand.learned_aliases:
            if a not in keep:
                changes.append({"type": "rollback_alias", "question": a["question"], "target": a["target"],
                                "why": f"回歸檢查：導致 {[b['id'] for b in broken]} 由對變錯"})
        if len(keep) == len(cand.learned_aliases):
            break
        cand = Rules(version=cand.version, min_score=cand.min_score, alias_min_sim=cand.alias_min_sim,
                     synonyms=cand.synonyms, learned_aliases=keep)
    changes.append({"type": "reject_proposal", "why": "回歸檢查無法通過，維持 base 規則"})
    return Rules(version=cand.version, min_score=base.min_score, alias_min_sim=base.alias_min_sim,
                 synonyms=dict(base.synonyms), learned_aliases=list(base.learned_aliases))


def write_rules(rules: Rules, changes: list[dict]) -> Path:
    path = RULES_DIR / f"{rules.version}.yaml"
    header = "# 自動產生：請審閱下方 changes 後再以 --activate 啟用\n"
    body = {"version": rules.version, "min_score": rules.min_score, "alias_min_sim": rules.alias_min_sim,
            "synonyms": rules.synonyms,
            "learned_aliases": rules.learned_aliases, "notes": rules.notes, "changes": changes}
    path.write_text(header + yaml.safe_dump(body, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="v1")
    ap.add_argument("--new", default="v2")
    ap.add_argument("--activate", action="store_true")
    ap.add_argument("--evidence", default=str(ROOT / "docs" / "evidence"))
    a = ap.parse_args()
    ev = Path(a.evidence)
    ev.mkdir(parents=True, exist_ok=True)

    dataset = load_dataset(ROOT / "eval" / "dataset.jsonl")
    holdout = load_dataset(ROOT / "eval" / "holdout.jsonl")
    base = Rules.load(ROOT / "skills", a.base)

    print(f"[1/4] 以 {a.base} 跑評估…")
    before = evaluate(dataset, rules=base)
    before_h = evaluate(holdout, rules=base)
    fails = log_failures(before, "before")
    print(f"      accuracy={before['metrics']['accuracy']}，失敗 {len(fails)} 題 → {FAIL_LOG.relative_to(ROOT)}")

    print("[2/4] 分析失敗並產生規則修正…")
    new_rules, changes = propose(base, before, dataset, a.new)
    path = write_rules(new_rules, changes)
    for c in changes:
        print(f"      - {c['type']}: {c.get('question', '')} {c.get('to', '')}  ({c['why']})")

    print(f"[3/4] 以 {a.new} 重跑同一份評估…")
    after = evaluate(dataset, rules=Rules.load(ROOT / "skills", a.new))
    after_h = evaluate(holdout, rules=Rules.load(ROOT / "skills", a.new))
    log_failures(after, "after")

    report = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "base": a.base, "new": a.new,
              "rules_file": str(path.relative_to(ROOT)), "changes": changes,
              "dataset": {"before": before["metrics"], "after": after["metrics"]},
              "holdout": {"before": before_h["metrics"], "after": after_h["metrics"]},
              "failures_before": [{k: f.get(k) for k in ("id", "question", "failure_type", "top_hit", "top_score")}
                                  for f in before["failures"]],
              "failures_after": [{k: f.get(k) for k in ("id", "question", "failure_type", "top_hit", "top_score")}
                                 for f in after["failures"]],
              "holdout_failures_after": [{k: f.get(k) for k in ("id", "question", "failure_type", "top_hit")}
                                         for f in after_h["failures"]]}
    (ev / "self_improve_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (ev / f"eval_{a.base}.json").write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    (ev / f"eval_{a.new}.json").write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding="utf-8")

    print("[4/4] 前後比較")
    for name, b, af in (("評估集", before["metrics"], after["metrics"]), ("holdout", before_h["metrics"], after_h["metrics"])):
        print(f"      {name}: " + "  ".join(f"{k} {b[k]}→{af[k]}" for k in b if k != "n"))
    if a.activate:
        (RULES_DIR / "ACTIVE").write_text(a.new + "\n")
        print(f"      ACTIVE → {a.new}")


if __name__ == "__main__":
    main()
