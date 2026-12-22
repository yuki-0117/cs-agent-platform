"""Agent Skills 載入器（SKILL.md：YAML frontmatter + Markdown 指示）。

漸進式揭露：Orchestrator 只看到每個 skill 的 name + description；
Worker 啟動時才載入完整內文當作 system prompt。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Skill:
    name: str
    description: str
    body: str
    allowed_tools: list[str] = field(default_factory=list)
    path: Path | None = None

    @property
    def summary(self) -> str:
        return f"- {self.name}: {self.description}"


def load_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError(f"{path} 缺少 frontmatter")
    _, fm, body = text.split("---", 2)
    meta = yaml.safe_load(fm) or {}
    for key in ("name", "description"):
        if not meta.get(key):
            raise ValueError(f"{path} frontmatter 缺少 {key}")
    return Skill(meta["name"], meta["description"], body.strip(), list(meta.get("allowed-tools") or []), path)


def load_skills(skills_dir: Path) -> dict[str, Skill]:
    return {s.name: s for s in (load_skill(p) for p in sorted(skills_dir.glob("*/SKILL.md")))}
