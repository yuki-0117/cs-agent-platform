"""SQLite 向量庫：chunk 文字 + 向量(BLOB)；查詢時以 numpy 做 cosine top-k。

entry 有兩種 kind：
- chunk：知識庫原文段落
- alias：自我改進學到的「失敗問句 → 正確段落」對照（target 指向 chunk id）
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Entry:
    id: str
    kind: str
    source: str
    title: str
    text: str
    target: str | None = None


class VectorStore:
    def __init__(self, path: Path):
        self.path = path
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.execute(
            """CREATE TABLE IF NOT EXISTS entries(
                id TEXT PRIMARY KEY, kind TEXT, source TEXT, title TEXT, text TEXT,
                target TEXT, vec BLOB)"""
        )
        self._cache: tuple[list[Entry], np.ndarray] | None = None

    def clear(self, kind: str | None = None) -> None:
        if kind:
            self.conn.execute("DELETE FROM entries WHERE kind=?", (kind,))
        else:
            self.conn.execute("DELETE FROM entries")
        self.conn.commit()
        self._cache = None

    def upsert(self, entries: list[Entry], vecs: np.ndarray) -> None:
        rows = [
            (e.id, e.kind, e.source, e.title, e.text, e.target, v.astype(np.float32).tobytes())
            for e, v in zip(entries, vecs, strict=True)
        ]
        self.conn.executemany("INSERT OR REPLACE INTO entries VALUES(?,?,?,?,?,?,?)", rows)
        self.conn.commit()
        self._cache = None

    def _load(self) -> tuple[list[Entry], np.ndarray]:
        if self._cache is None:
            rows = self.conn.execute("SELECT id,kind,source,title,text,target,vec FROM entries").fetchall()
            ents = [Entry(*r[:6]) for r in rows]
            mat = np.stack([np.frombuffer(r[6], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 1))
            self._cache = (ents, mat)
        return self._cache

    def get(self, entry_id: str) -> Entry | None:
        ents, _ = self._load()
        return next((e for e in ents if e.id == entry_id), None)

    def search(self, qvec: np.ndarray, k: int = 5) -> list[tuple[Entry, float]]:
        ents, mat = self._load()
        if not ents:
            return []
        sims = mat @ qvec.astype(np.float32)
        order = np.argsort(-sims)[: max(k, 1)]
        return [(ents[i], float(sims[i])) for i in order]

    def count(self, kind: str = "chunk") -> int:
        return self.conn.execute("SELECT COUNT(*) FROM entries WHERE kind=?", (kind,)).fetchone()[0]
