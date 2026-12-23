# 分工說明

本專案由一人獨立完成。

| 成員 | 學號 | 負責部分 |
|---|---|---|
| 張慈祐 | S13490062 | 全部：需求與情境設定、Agent loop、自建 MCP server、RAG 與評估、自我改進、護欄與紅隊測試、容器化與 CI、K8s、監測、文件、發表 |

## 各部分對應檔案

| 項目 | 主要檔案 |
|---|---|
| S1 Agent 與工具 | `app/agent/`、`mcp_server/` |
| S2 RAG 與評估 | `app/rag/`、`data/kb/`、`eval/` |
| S3 自我改進 | `improve/`、`skills/cs-knowledge/rules/` |
| S4 容器化與 CI | `Dockerfile`、`compose.yaml`、`.github/workflows/` |
| S5 文件 | `README.md`、`docs/` |
| 加分項目 | `app/multiagent/`、`k8s/`、`monitoring/`、`eval/run_redteam.py` |

開發過程中使用 Claude 與 ChatGPT 協助，詳見 [`docs/AI_USAGE.md`](docs/AI_USAGE.md)。
