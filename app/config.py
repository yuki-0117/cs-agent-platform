"""集中設定：全部由環境變數控制，方便 docker compose / K8s 覆寫。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    # LLM：offline = 內建確定性規劃器（CI / 評估可重現）；openai = 任何 OpenAI 相容端點（OpenAI、Ollama、Groq…）
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "offline"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "gpt-4o-mini"))
    openai_base_url: str = field(default_factory=lambda: _env("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY", ""))

    # Agent
    agent_mode: str = field(default_factory=lambda: _env("AGENT_MODE", "multi"))  # multi | single
    max_steps: int = field(default_factory=lambda: int(_env("MAX_STEPS", "6")))
    guardrails: bool = field(default_factory=lambda: _env("GUARDRAILS", "on").lower() != "off")

    # MCP
    mcp_transport: str = field(default_factory=lambda: _env("MCP_TRANSPORT", "stdio"))  # stdio | http | inprocess
    mcp_url: str = field(default_factory=lambda: _env("MCP_URL", "http://localhost:8100/mcp"))

    # 資料
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR", str(ROOT / "data" / "runtime"))))
    kb_dir: Path = field(default_factory=lambda: Path(_env("KB_DIR", str(ROOT / "data" / "kb"))))
    skills_dir: Path = field(default_factory=lambda: Path(_env("SKILLS_DIR", str(ROOT / "skills"))))
    rules_version: str = field(default_factory=lambda: _env("RULES_VERSION", ""))  # 空字串 = 讀 ACTIVE 檔
    top_k: int = field(default_factory=lambda: int(_env("TOP_K", "3")))

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "audit").mkdir(parents=True, exist_ok=True)

    @property
    def state_db(self) -> Path:
        return self.data_dir / "state.sqlite"

    @property
    def vector_db(self) -> Path:
        return self.data_dir / "vectors.sqlite"

    @property
    def audit_log(self) -> Path:
        return self.data_dir / "audit" / "audit.jsonl"


def get_settings(**overrides) -> Settings:
    s = Settings()
    for k, v in overrides.items():
        setattr(s, k, v)
    s.ensure_dirs()
    return s
