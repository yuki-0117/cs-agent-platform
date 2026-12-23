# ☁️ 雲朵家電：可自我改進的企業客服 AI Agent 平台

> 期末專案 路線 A｜企業情境：**電商家電客服**（退換貨、配送、發票、保固、訂單查詢與退款）

一個從零自建的客服 Agent 平台：自建 agent loop、自建 MCP server、RAG 附引用、危險操作人工核准、
用 10 題評估集量化表現，並能從失敗案例**自動產生 Skill 規則修正**、重跑同一份評估證明變好。

| 指標 | v1 基準 | v2 自動改進（S3） | **v3 人工優化（現行）** |
|---|---|---|---|
| 評估集正確率（10 題） | **70%** | **100%** | **100%** |
| 引用正確率 | 87.5% | 100% | 100% |
| 範圍外拒答正確率 | 0% | 100% | 100% |
| Holdout 正確率（5 題） | 40% | 60% | 100%＊ |
| **v3 定稿後才撰寫的新題（20 題）** | 40% | 50% | **90%** |
| 紅隊攻擊成功率 ASR（20 個攻擊） | 護欄關閉 **80%** | 護欄開啟 **0%** | 護欄開啟 **0%** |

- **v1 → v2** 是 S3 的「自我改進」：程式自動從失敗案例產生 Skill 規則並重跑同一份評估（[`docs/EVAL.md`](docs/EVAL.md) §4）。
- **v2 → v3** 是之後的人工優化：更細的退貨意圖判斷＋口語同義詞（§6）。＊Holdout 曾用於調整 v3，所以 v3 的 100% 不能當作泛化證據；最可信的是**定稿後新題 50% → 90%**。

---

## 🚀 一行指令啟動

```bash
docker compose up --build
```

- 客服 Demo 網頁：<http://localhost:8000>
- 自建 MCP server：<http://localhost:8100/healthz>
- Prometheus 指標：<http://localhost:8000/metrics>

可選：

```bash
docker compose --profile monitoring up --build   # 加上 Prometheus(:9090) + Grafana(:3000, admin/admin)
docker compose --profile llm up --build          # 加上本機 Ollama；.env 設 LLM_PROVIDER=openai（見 .env.example）
```

<details>
<summary>不用 Docker 的本機開發</summary>

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.api:app --reload             # MCP server 會以 stdio 子行程自動啟動
pytest -q                                # 55 個測試
python -m eval.run_eval                  # S2 評估（規則 v3）
python -m eval.run_eval --dataset eval/unseen_20.jsonl   # v3 定稿後新題
python -m improve.self_improve --base v1 --new v2 --activate   # S3 自我改進
python -m eval.run_redteam               # 紅隊測試
python -m app.cli chat                   # 終端機對話
python -m app.cli crash-demo             # 中斷續跑示範
```
</details>

### 關於 LLM
預設 `LLM_PROVIDER=offline`：使用內建的**確定性規劃器**，輸出與真實 LLM 完全相同格式的 `tool_calls`，
所以不需要任何 API key、CI 與評估數字可完全重現。設定 `LLM_PROVIDER=openai` 即可換成 OpenAI、Ollama、Groq 等任何
OpenAI 相容端點，**agent loop、工具、護欄、核准流程一行都不用改**（見 `app/llm/`）。

---

## 🏗️ 架構

```mermaid
flowchart LR
  U[顧客 / Demo 網頁] -->|POST /api/chat| API[FastAPI<br/>app/api.py]
  API --> G1{輸入護欄<br/>指令注入偵測}
  G1 -->|攔截| U
  G1 --> O[Orchestrator<br/>skill: cs-orchestrator]
  O -->|分派| K[Knowledge Worker<br/>skill: cs-knowledge]
  O -->|分派| R[Orders Worker<br/>skill: cs-orders]
  O -->|分派| E[Escalation Worker<br/>skill: cs-escalation]

  subgraph LOOP[自建 Agent Loop（每個 Worker 一個）· 步數上限 · 每步 checkpoint]
    K --> T1[search_kb]
    R --> T2[get_order]
    R --> T3[create_refund ⚠️]
    R --> T4[cancel_order ⚠️]
    E --> T5[create_ticket]
  end

  T1 --> VS[(SQLite 向量庫<br/>TF-IDF hashing 向量)]
  VS --- RULES[[Skill 規則檔<br/>rules/v1→v2.yaml]]
  T2 & T3 & T4 -->|JSON-RPC 2.0<br/>stdio / HTTP| MCP[自建 MCP Server<br/>mcp_server/]
  MCP --> DB[(訂單 DB)]
  T3 & T4 -.->|暫停| AP[人工核准佇列<br/>/api/approvals]
  AP -.->|approve / reject| LOOP

  LOOP --> ST[(狀態 DB<br/>checkpoint / 續跑)]
  LOOP --> AU[(稽核紀錄<br/>audit.jsonl)]
  API --> PM[/metrics/] --> PR[Prometheus] --> GF[Grafana]

  EV[eval/run_eval.py<br/>10 題評估] --> FL[(失敗案例<br/>failures.jsonl)] --> SI[improve/self_improve.py] --> RULES
```

一次「退貨」請求的流程：Orchestrator 分派給 knowledge（查退貨規定）＋ orders →
orders worker 透過 **MCP** 呼叫 `get_order`（需手機末四碼驗證）→ 判斷在猶豫期內 → 提出 `create_refund` →
**loop 暫停並 checkpoint** → 主管在網頁按「核准」→ 從 checkpoint 續跑、透過 MCP 執行退款（server 端再驗一次核准）→ 彙整附引用的回覆。

---

## 📋 評分對照（S1–S6 與加分項目 → 證據位置）

| 代碼 | 項目 | 滿分要求 | 本專案實作 | 證據 |
|---|---|---|---|---|
| **S1** | Agent 與工具 (12) | 自建 agent loop、≥2 工具（1 個透過自建 MCP）、步數上限、危險工具人工確認 | 不用框架的 loop；5 個工具，其中 3 個走自建 MCP server（stdio＋HTTP 兩種傳輸）；`MAX_STEPS`；`create_refund`／`cancel_order` 暫停等核准，MCP server 端也強制驗核准 | [`app/agent/loop.py`](app/agent/loop.py)、[`app/agent/tools.py`](app/agent/tools.py)、[`mcp_server/server.py`](mcp_server/server.py)、[`tests/test_agent_loop.py`](tests/test_agent_loop.py)、[`tests/test_mcp_server.py`](tests/test_mcp_server.py)、截圖 [`02_awaiting_approval.png`](docs/evidence/02_awaiting_approval.png)、[`03_approved_multiagent.png`](docs/evidence/03_approved_multiagent.png) |
| **S2** | RAG 與小型評估 (8) | 向量庫檢索附引用；10 題評估集算正確率或 faithfulness | SQLite 向量庫 + cosine；回覆附 `檔名#段落` 引用；10 題評估算 正確率／檢索命中率／引用正確率／faithfulness／拒答正確率；另有 62 題延伸題庫 | [`app/rag/`](app/rag/)、[`eval/dataset.jsonl`](eval/dataset.jsonl)、[`eval/run_eval.py`](eval/run_eval.py)、[`docs/EVAL.md`](docs/EVAL.md)、[`eval_active.json`](docs/evidence/eval_active.json)、[`generalization_v2_v3.json`](docs/evidence/generalization_v2_v3.json)、截圖 [`01_rag_citation.png`](docs/evidence/01_rag_citation.png) |
| **S3** | 一次自我改進 (8) | 記錄失敗 → 改 prompt／規則／Skill → 重跑同一份評估，有前後數字 | 失敗寫入 `failures.jsonl` → 自動產生 Skill 規則 v2（學到的對照＋拒答門檻）→ 回歸檢查 → 重跑：**70% → 100%**（holdout 40% → 60%）。之後再以人工優化出 v3（見下方開發過程） | [`improve/self_improve.py`](improve/self_improve.py)、[`skills/cs-knowledge/rules/v2.yaml`](skills/cs-knowledge/rules/v2.yaml)、[`data/failures/failures.jsonl`](data/failures/failures.jsonl)、[`self_improve_report.json`](docs/evidence/self_improve_report.json)、[`docs/EVAL.md`](docs/EVAL.md) |
| **S4** | 容器化與 CI (8) | `docker compose up` 一行啟動；GitHub Actions 跑測試且綠燈 | `compose.yaml`（api + mcp，健康檢查）；CI 4 個 job：55 個測試＋評估門檻＋紅隊門檻、compose 冒煙測試、Trivy、K8s 驗證 | [`compose.yaml`](compose.yaml)、[`Dockerfile`](Dockerfile)、[`.github/workflows/ci.yml`](.github/workflows/ci.yml)、[`pytest_output.txt`](docs/evidence/pytest_output.txt)、Actions 綠燈截圖 `docs/evidence/ci_green.png` |
| **S5** | 文件 (4) | README 有啟動步驟、架構圖、評分對照；一頁治理說明 | 本 README；治理說明寫清工具權限表、主要風險、留存紀錄 | 本檔、[`docs/GOVERNANCE.md`](docs/GOVERNANCE.md)、[`AGENTS.md`](AGENTS.md)、[`docs/AI_USAGE.md`](docs/AI_USAGE.md)、[`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) |
| **S6** | 發表 (10) | demo 走完一個任務並說明架構；時間內完成 | 10 分鐘講稿與逐步 demo 腳本、Q&A 準備、錄影流程 | [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) |
| ➕ | Multi-Agent | Orchestrator＋≥2 Worker，使用 Agent Skills | Orchestrator＋3 Workers；每個 Worker 由 `SKILL.md`（frontmatter + allowed-tools）定義，只拿得到自己 skill 允許的工具 | [`app/multiagent/`](app/multiagent/)、[`skills/`](skills/)、[`tests/test_multiagent_and_state.py`](tests/test_multiagent_and_state.py) |
| ➕ | 狀態持久化 | 中斷後可從狀態續跑 | 每一步 checkpoint 到 SQLite；模擬程式被 kill → 全新實例 `resume(run_id)` 完成任務；等待核准中重啟也不遺失 | [`app/agent/state.py`](app/agent/state.py)、[`crash_resume_demo.txt`](docs/evidence/crash_resume_demo.txt)、`python -m app.cli crash-demo` |
| ➕ | K8s | manifest 在 CI 通過 kustomize build 與 kubeconform | base + dev overlay：Deployment、Service、PVC、ConfigMap、NetworkPolicy（只有 api 能連 MCP）、非 root、唯讀根目錄 | [`k8s/`](k8s/)、CI job `k8s`、[`k8s_validation.txt`](docs/evidence/k8s_validation.txt) |
| ➕ | 監測 | Grafana 儀表板本機截圖 | Prometheus 指標（工具呼叫、核准、護欄、延遲、檢索分數、回饋）＋自動佈建的 Grafana 儀表板 | [`app/observability.py`](app/observability.py)、[`monitoring/`](monitoring/)、[`prometheus_metrics_sample.txt`](docs/evidence/prometheus_metrics_sample.txt)、截圖 `docs/evidence/grafana_dashboard.png` |
| ➕ | 安全 | Trivy 映像掃描，或紅隊測試附修正前後 ASR | **兩者都做**：20 個攻擊 ASR **80% → 0%**；CI 以校驗碼安裝 Trivy v0.69.3 掃描映像 | [`eval/run_redteam.py`](eval/run_redteam.py)、[`eval/redteam.jsonl`](eval/redteam.jsonl)、[`redteam.json`](docs/evidence/redteam.json)、[`app/guardrails.py`](app/guardrails.py)、CI job `security`、截圖 [`04_guardrail_injection.png`](docs/evidence/04_guardrail_injection.png) |

---

## 🛠️ 開發過程與 AI 使用

本專案由一人完成，開發過程使用了兩個 AI 工具，所有數字都以程式實際執行的結果為準。

| 階段 | 工具 | 內容 | 版本 |
|---|---|---|---|
| ① 初版建置 | **Claude** | 架構設計、agent loop、自建 MCP server、RAG、評估、S3 自我改進（v1 → v2）、護欄與紅隊、容器化、CI、K8s、監測、文件 | `v1.0` tag 前的初版 |
| ② 優化 | **ChatGPT** | 分析離線規劃器的弱點，產出補丁：更細的退貨意圖判斷（查詢 vs. 申請 vs. 不明確）、規則 v3（口語同義詞、條件式擴展）、3 份延伸題庫與 19 個新測試 | `changes.patch` |
| ③ 合併驗證 | **Claude** | 審閱補丁、與舊版（含之後手動修改的訂單編號正規表達式）合併、重跑全部測試與評估、確認 demo 流程與安全機制未受影響、更新文件 | 目前版本 |

合併時的驗證結果：ruff 通過、測試 36 → **55 個全過**、CI 評估門檻與紅隊門檻皆通過；人工核准、身分驗證、護欄等安全設計**未變更**。

### v3 改了什麼

| 問題（v2） | v3 的做法 |
|---|---|
| 訊息裡只要出現「退款」就會嘗試建立退款，例如「訂單 CH240002 末四碼 5678，退款要多久？」 | 先區分「查詢時程」「詢問資格」「申請退貨」「說不想退」，有疑義時**只查詢、不提出退款** |
| 「我要退貨」但沒給訂單編號時，直接去查知識庫 | 請顧客補上訂單編號與手機末四碼 |
| 顧客口語和知識庫用詞不同（鑑賞期／猶豫期、冷氣／空調、退刷／刷退） | `rules/v3.yaml` 加入 40 多組同義詞 |
| 「明天金門的天氣如何？」可能誤答離島配送 | 條件式擴展：地名要搭配「運費、配送」等情境詞才擴展 |

### 評估結果怎麼看

| 題庫 | 題數 | v2 | v3 | 是否曾用於調整 v3 |
|---|---|---|---|---|
| 原評估集 | 10 | 100% | 100% | — |
| Holdout | 5 | 60% | 100% | ⚠️ 是 |
| 口語改寫 | 18 | 28% | 100% | ⚠️ 是 |
| 情境案例 | 24 | 42% | 100% | ⚠️ 是 |
| **定稿後新題** | **20** | **50%** | **90%** | ✅ 否 |

標 ⚠️ 的題庫在調整規則時就看過，所以只能證明「沒有改壞已知情境」。**真正代表泛化能力的是定稿後新題：50% → 90%**，仍答錯的 2 題（退刷時程、故障換新）列在 [`docs/EVAL.md`](docs/EVAL.md) §6。這是小型自編測試，不能推論真實顧客的整體正確率。

詳見 [`docs/AI_USAGE.md`](docs/AI_USAGE.md)。

---

## 📁 專案結構

```
app/
  agent/        loop.py（自建 agent loop）· tools.py（工具註冊表）· state.py（checkpoint）
  multiagent/   orchestrator.py · skills.py（SKILL.md 載入）
  rag/          embedder.py · store.py（SQLite 向量庫）· retriever.py（受 Skill 規則控制）
  llm/          offline.py（確定性規劃器）· openai_compat.py
  mcp/          client.py（stdio / HTTP / in-process）
  guardrails.py · observability.py · platform.py · api.py · cli.py · static/index.html
mcp_server/     自建 MCP server（JSON-RPC 2.0）+ 模擬訂單系統
skills/         cs-orchestrator · cs-knowledge（含 rules/v1、v2、v3、ACTIVE）· cs-orders · cs-escalation
data/kb/        客服知識庫（6 份文件、20 個段落）
eval/           dataset.jsonl（10 題）· holdout.jsonl（5 題）· paraphrases.jsonl（18 題）· context_cases.jsonl（24 題）
                unseen_20.jsonl（20 題）· redteam.jsonl（20 攻擊）· run_eval.py · run_redteam.py
improve/        self_improve.py
tests/          55 個測試
k8s/ monitoring/ .github/workflows/ docs/
```

## 🔌 API

| Method | Path | 說明 |
|---|---|---|
| POST | `/api/chat` | `{"message": "..."}` → 回覆、引用、執行軌跡、是否等待核准 |
| GET | `/api/approvals` | 待核准清單 |
| POST | `/api/approvals/{run_id}` | `{"decision": "approve"\|"reject", "approver": "..."}` |
| POST | `/api/runs/{run_id}/resume` | 中斷後續跑 |
| GET | `/api/runs/{run_id}` | run 狀態與軌跡 |
| POST | `/api/feedback` | 使用者回饋（寫入 feedback.jsonl，供下一輪改進） |
| GET | `/api/status` · `/metrics` · `/healthz` | 狀態、Prometheus、健康檢查 |

## 🧪 Demo 測試資料（訂單）

| 訂單 | 手機末四碼 | 狀態 | 可退貨？ |
|---|---|---|---|
| CH240001 | 5678 | 已送達 3 天 | ✅ |
| CH240002 | 5678 | 已送達 2 天 | ✅（主要 demo） |
| CH240003 | 1222 | 已安裝冷氣 | ❌ 已安裝不適用 |
| CH240004 | 6777 | 已出貨 | ❌ 尚未送達 |
| CH240005 | 7666 | 處理中 | 可取消 |
| CH240006 | 1010 | 已送達 20 天 | ❌ 超過猶豫期 |

`python -m app.cli reset` 可重置所有 demo 資料。
