"""LLM 介面：輸入 OpenAI 格式 messages + tools，回傳一則 assistant message（可能含 tool_calls）。"""
from __future__ import annotations

import json
import uuid
from typing import Any, Protocol


class LLM(Protocol):
    name: str

    def chat(self, messages: list[dict], tools: list[dict]) -> dict: ...


def tool_call(name: str, args: dict[str, Any]) -> dict:
    return {
        "id": f"call_{uuid.uuid4().hex[:10]}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def assistant(content: str = "", calls: list[dict] | None = None) -> dict:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return msg


def get_llm(settings) -> LLM:
    if settings.llm_provider == "openai":
        from app.llm.openai_compat import OpenAICompatLLM

        return OpenAICompatLLM(settings.openai_base_url, settings.openai_api_key, settings.llm_model)
    from app.llm.offline import OfflinePlanner

    return OfflinePlanner()
