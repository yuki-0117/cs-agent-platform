"""向量化。

- HashingEmbedder（預設）：中文字元 bigram + 英數詞 → hashing trick → TF-IDF 加權 → L2 正規化。
  不需下載模型、完全確定性，CI 與評估可重現。
- OpenAIEmbedder：任何 OpenAI 相容的 /embeddings 端點（OpenAI、Ollama nomic-embed-text 等）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path

import numpy as np

DIM = 2048
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9][a-z0-9,\.]*")
# 通用疑問／功能詞 bigram：問句很常見、知識庫很少見，若不過濾會讓 IDF 偏高、主導問句向量
STOP_BIGRAMS = {"可以", "怎麼", "麼辦", "什麼", "請問", "你們", "我們", "我的", "多久", "幾天", "是幾",
                "哪裡", "在哪", "有沒", "沒有", "能不", "不能", "是不", "不是", "一下", "幫我"}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return text


def tokenize(text: str) -> list[str]:
    text = normalize(text)
    toks: list[str] = []
    for run in _CJK.findall(text):
        if len(run) == 1:
            toks.append(run)
        toks.extend(b for b in (run[i : i + 2] for i in range(len(run) - 1)) if b not in STOP_BIGRAMS)
    for w in _WORD.findall(text):
        toks.append(w.strip(",."))
    return [t for t in toks if t]


def _bucket(tok: str) -> int:
    return int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], "little") % DIM


class HashingEmbedder:
    name = "hashing-tfidf"

    def __init__(self, idf: np.ndarray | None = None):
        self.idf = idf if idf is not None else np.ones(DIM, dtype=np.float32)

    def fit(self, corpus: list[str]) -> HashingEmbedder:
        df = np.zeros(DIM, dtype=np.float32)
        for doc in corpus:
            for b in {_bucket(t) for t in tokenize(doc)}:
                df[b] += 1
        n = max(len(corpus), 1)
        self.idf = np.log((n + 1) / (df + 1)).astype(np.float32) + 1.0
        return self

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(DIM, dtype=np.float32)
        for t in tokenize(text):
            v[_bucket(t)] += 1.0
        nz = v > 0
        v[nz] = (1.0 + np.log(v[nz])) * self.idf[nz]
        norm = float(np.linalg.norm(v))
        return v / norm if norm else v

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts]) if texts else np.zeros((0, DIM), np.float32)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"name": self.name, "idf": self.idf.tolist()}))

    @classmethod
    def load(cls, path: Path) -> HashingEmbedder:
        return cls(np.array(json.loads(path.read_text())["idf"], dtype=np.float32))


class OpenAIEmbedder:
    name = "openai-compatible"

    def __init__(self, base_url: str, api_key: str, model: str):
        import httpx

        self._client = httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {api_key}"}, timeout=60)
        self.model = model

    def fit(self, corpus: list[str]) -> OpenAIEmbedder:
        return self

    def embed(self, texts: list[str]) -> np.ndarray:
        r = self._client.post("/embeddings", json={"model": self.model, "input": texts})
        r.raise_for_status()
        arr = np.array([d["embedding"] for d in r.json()["data"]], dtype=np.float32)
        return arr / np.clip(np.linalg.norm(arr, axis=1, keepdims=True), 1e-9, None)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"name": self.name, "model": self.model}))


def overlap_ratio(sentence: str, context: str) -> float:
    """句子 bigram 有多少比例出現在 context 中；用於 faithfulness 計算。"""
    s = set(tokenize(sentence))
    if not s:
        return 1.0
    c = set(tokenize(context))
    return len(s & c) / len(s)


_ = math  # keep import for readers extending scoring
