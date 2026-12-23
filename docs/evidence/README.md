# 證據清單

| 檔案 | 對應 | 產生方式 |
|---|---|---|
| `01_rag_citation.png` | S2 | Demo 網頁：知識庫問答附引用 |
| `02_awaiting_approval.png` | S1 | 退款暫停、核准佇列卡片 |
| `03_approved_multiagent.png` | S1、Multi-Agent | 核准後完成；右側軌跡顯示 Orchestrator → 2 Workers、MCP 工具呼叫 |
| `04_guardrail_injection.png` | 安全 | 指令注入被攔截 |
| `05_out_of_scope_refusal.png` | S2／S3 | 範圍外問題拒答 |
| `eval_v1.json` / `eval_v2.json` / `eval_v3.json` / `eval_active.json` | S2、S3 | `python -m eval.run_eval --rules v1 --out ...`（active = v3） |
| `generalization_v2_v3.json` | S2 延伸 | 5 份題庫在 v2、v3 的比較，含每份是否曾用於調整 |
| `self_improve_report.json` | S3 | `python -m improve.self_improve --base v1 --new v2` |
| `failures_log.jsonl` | S3 | 失敗案例紀錄（同 `data/failures/failures.jsonl`） |
| `redteam.json` | 安全 | `python -m eval.run_redteam --out ...`（ASR 80% → 0%） |
| `crash_resume_demo.txt` | 狀態持久化 | `python -m app.cli crash-demo` |
| `k8s_validation.txt` | K8s | `kustomize build k8s/overlays/dev \| kubeconform -strict` |
| `pytest_output.txt` | S4 | `ruff check . && pytest -v`（55 passed） |
| `prometheus_metrics_sample.txt` | 監測 | `curl localhost:8000/metrics` |
| `audit_log_sample.jsonl` | 治理 | 稽核紀錄範例 |

## ⚠️ 需要在自己電腦補上的截圖（push 之後）
| 檔名 | 怎麼做 |
|---|---|
| `ci_green.png` | push 到 GitHub → Actions 分頁 → 4 個 job 全綠的畫面截圖 |
| `grafana_dashboard.png` | `docker compose --profile monitoring up --build -d` → `python scripts/generate_traffic.py --rounds 5` → 開 <http://localhost:3000> → Dashboards → CS Agent → 「雲朵家電 客服 AI Agent」截圖 |
| `compose_up.png`（建議） | 終端機 `docker compose up --build` 啟動成功的畫面 |
| `trivy_report.png`（建議） | Actions → security job 的 Trivy 表格輸出，或下載 `trivy-report` artifact |
