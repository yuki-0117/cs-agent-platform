"""建索引 + 檢索。檢索行為由 Skill 規則檔（skills/cs-knowledge/rules/*.yaml）控制，
自我改進流程只需改規則檔、不需改程式碼。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from app.config import Settings
from app.rag.embedder import HashingEmbedder, OpenAIEmbedder, tokenize
from app.rag.store import Entry, VectorStore


@dataclass
class Rules:
    version: str = "v1"
    min_score: float = 0.0
    alias_min_sim: float = 0.4  # alias 只在「近似重複問句」時生效，避免學到的問句綁架其他問題
    synonyms: dict[str, str] = field(default_factory=dict)
    learned_aliases: list[dict] = field(default_factory=list)
    notes: str = ""
    context_terms: list = field(default_factory=list)
    require_overlap: bool = False

    @classmethod
    def load(cls, skills_dir: Path, version: str = "") -> Rules:
        rules_dir = skills_dir / "cs-knowledge" / "rules"
        if not version:
            active = rules_dir / "ACTIVE"
            version = active.read_text().strip() if active.exists() else "v1"
        data = yaml.safe_load((rules_dir / f"{version}.yaml").read_text(encoding="utf-8")) or {}
        return cls(
            version=data.get("version", version),
            min_score=float(data.get("min_score", 0.0)),
            alias_min_sim=float(data.get("alias_min_sim", 0.4)),
            synonyms=data.get("synonyms") or {},
            learned_aliases=data.get("learned_aliases") or [],
            notes=data.get("notes", ""),
            context_terms=data.get("context_terms") or [],
            require_overlap=bool(data.get("require_overlap", False)),
        )


@dataclass
class Hit:
    chunk_id: str
    source: str
    title: str
    text: str
    score: float
    via_alias: bool = False

    @property
    def citation(self) -> str:
        return self.chunk_id


def chunk_markdown(path: Path) -> list[Entry]:
    text = path.read_text(encoding="utf-8")
    doc_title = ""
    out: list[Entry] = []
    for block in re.split(r"(?m)^(?=## )", text):
        block = block.strip()
        if block.startswith("# "):
            first, _, rest = block.partition("\n")
            doc_title = first[2:].strip()
            block = rest.strip()
            if not block.startswith("## "):
                continue
        if not block.startswith("## "):
            continue
        heading, _, body = block.partition("\n")
        heading = heading[3:].strip()
        out.append(
            Entry(
                id=f"{path.name}#{heading}",
                kind="chunk",
                source=path.name,
                title=f"{doc_title}／{heading}" if doc_title else heading,
                text=f"{heading}：{body.strip()}",
            )
        )
    return out


class Retriever:
    def __init__(self, settings: Settings, rules: Rules | None = None):
        self.s = settings
        self.store = VectorStore(settings.vector_db)
        self._emb_path = settings.data_dir / "embedder.json"
        self.embedder = self._make_embedder()
        if self.store.count("chunk") == 0:
            self.build_index()
        self.rules = rules or Rules.load(settings.skills_dir, settings.rules_version)
        self.sync_aliases()

    def _make_embedder(self):
        import os

        if os.environ.get("EMBEDDER", "hashing") == "openai":
            return OpenAIEmbedder(self.s.openai_base_url, self.s.openai_api_key,
                                  os.environ.get("EMBED_MODEL", "text-embedding-3-small"))
        if self._emb_path.exists():
            return HashingEmbedder.load(self._emb_path)
        return HashingEmbedder()

    def build_index(self, kb_dir: Path | None = None) -> int:
        kb_dir = kb_dir or self.s.kb_dir
        chunks = [c for p in sorted(kb_dir.glob("*.md")) for c in chunk_markdown(p)]
        self.embedder.fit([c.text for c in chunks])
        self.embedder.save(self._emb_path)
        self.store.clear()
        self.store.upsert(chunks, self.embedder.embed([c.text for c in chunks]))
        return len(chunks)

    def set_rules(self, rules: Rules) -> None:
        self.rules = rules
        self.sync_aliases()

    def sync_aliases(self) -> None:
        self.store.clear("alias")
        aliases = [a for a in self.rules.learned_aliases if self.store.get(a["target"])]
        if not aliases:
            return
        ents = [
            Entry(id=f"alias::{i}", kind="alias", source="", title="", text=a["question"], target=a["target"])
            for i, a in enumerate(aliases)
        ]
        self.store.upsert(ents, self.embedder.embed([a["question"] for a in aliases]))

    def rewrite(self, query: str) -> str:
        extra = [exp for term, exp in self.rules.synonyms.items() if term in query]
        for topics, cues, expansion in self.rules.context_terms:
            if any(t in query for t in topics) and any(c in query for c in cues):
                extra.append(expansion)
        return query + (" " + " ".join(dict.fromkeys(extra)) if extra else "")

    def search(self, query: str, k: int | None = None) -> list[Hit]:
        k = k or self.s.top_k
        q = self.rewrite(query)
        raw = self.store.search(self.embedder.embed([q])[0], k=k * 4)
        # 僅限 hashing 模式。相同雜湊桶不代表真的有共同詞，語意向量不適用此條件。
        check_tokens = self.rules.require_overlap and isinstance(self.embedder, HashingEmbedder)
        tokens = set(tokenize(q)) if check_tokens else set()
        best: dict[str, Hit] = {}
        for ent, score in raw:
            if check_tokens and tokens.isdisjoint(tokenize(ent.text)):
                continue
            via = ent.kind == "alias"
            if via and score < self.rules.alias_min_sim:
                continue
            chunk = self.store.get(ent.target) if via else ent
            if chunk is None:
                continue
            if chunk.id not in best or score > best[chunk.id].score:
                best[chunk.id] = Hit(chunk.id, chunk.source, chunk.title, chunk.text, score, via)
        return sorted(best.values(), key=lambda h: -h.score)[:k]

    def answerable(self, hits: list[Hit]) -> bool:
        return bool(hits) and hits[0].score >= self.rules.min_score
