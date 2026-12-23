# AGENTS.md — 給 coding agent 的專案說明

## 專案是什麼
雲朵家電（虛構電商）的客服 AI Agent 平台。Python 3.12、FastAPI、SQLite，**不使用 LangChain/LangGraph 等 agent 框架**——agent loop、MCP server、向量庫都是自建，這是作業要求，請勿引入框架取代。

## 常用指令
```bash
pip install -r requirements-dev.txt
ruff check . && pytest -q                       # 必須全過
python -m eval.run_eval --min-accuracy 0.9      # 評估門檻（CI 同）
python -m eval.run_redteam --max-asr 0.1        # 紅隊門檻（CI 同）
uvicorn app.api:app --reload                    # 開發伺服器 :8000
docker compose up --build                       # 完整啟動
```

## 程式地圖
| 想改… | 去這裡 |
|---|---|
| agent 每一步怎麼跑、步數上限、核准暫停 | `app/agent/loop.py` |
| 新增／修改工具 | `app/agent/tools.py`（危險工具設 `dangerous=True` 並提供 `validate`） |
| MCP 工具（訂單系統） | `mcp_server/server.py` 的 `TOOLS` 與 `tool_*` 方法 |
| Worker 行為與可用工具 | `skills/<name>/SKILL.md`（frontmatter 的 `allowed-tools`） |
| 檢索行為（同義詞、拒答門檻、學到的對照） | `skills/cs-knowledge/rules/<version>.yaml`，`ACTIVE` 決定啟用版本 |
| 分派邏輯 | `app/multiagent/orchestrator.py` |
| 護欄 | `app/guardrails.py` |
| 離線規劃器（無 API key 時的 LLM 替身） | `app/llm/offline.py` |

## 規則
- **不可**移除或繞過危險工具的人工核准；它刻意不受 `GUARDRAILS` 開關控制。
- 改了檢索、規劃器或護欄 → 重跑 `run_eval` 與 `run_redteam`，並更新 `docs/EVAL.md` 數字。
- 修改規則請新增版本檔（v3.yaml…），不要直接改已發佈的 v1/v2/v3；以 `improve/self_improve.py --base v3 --new v4` 產生。評估新規則時，請用**沒用於調整**的題目。
- 測試一律用 `tmp_path` 資料目錄與 `MCP_TRANSPORT=inprocess`（見 `tests/conftest.py`），不要寫入 `data/runtime/`。
- 文件與使用者介面用繁體中文；程式識別字用英文。
- 新增 GitHub Action 一律以 commit SHA 釘選。
