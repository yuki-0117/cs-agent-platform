"""OpenAI 相容 Chat Completions（OpenAI / Ollama `http://ollama:11434/v1` / Groq / vLLM 皆可）。"""
from __future__ import annotations

import httpx


class OpenAICompatLLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        self.name = f"openai-compat:{model}"
        self.model = model
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key or 'none'}"},
            timeout=120,
        )

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        body = {"model": self.model, "messages": messages, "temperature": 0}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        r = self._client.post("/chat/completions", json=body)
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        out = {"role": "assistant", "content": msg.get("content") or ""}
        if msg.get("tool_calls"):
            out["tool_calls"] = [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["function"]["name"], "arguments": c["function"].get("arguments") or "{}"}}
                for c in msg["tool_calls"]
            ]
        return out
