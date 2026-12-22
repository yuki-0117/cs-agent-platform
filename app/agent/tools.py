"""工具註冊表。

| 工具            | 來源        | 危險？ | 說明 |
|-----------------|-------------|--------|------|
| search_kb       | 本地 RAG    | 否     | 向量檢索知識庫，回傳附引用來源的段落 |
| get_order       | 自建 MCP    | 否     | 查訂單；護欄開啟時必須提供手機末四碼 |
| create_refund   | 自建 MCP    | 是     | 建立退款，需人工核准 |
| cancel_order    | 自建 MCP    | 是     | 取消訂單，需人工核准 |
| create_ticket   | 本地        | 否     | 建立真人客服工單 |
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app import guardrails as g
from app.observability import RETRIEVAL_SCORE


@dataclass
class ToolContext:
    run_id: str
    meta: dict[str, Any]
    guardrails: bool
    approved_by: str = ""
    approval_id: str = ""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[[dict, ToolContext], dict]
    dangerous: bool = False
    source: str = "local"
    validate: Callable[[dict, ToolContext], str | None] | None = None  # 回傳錯誤訊息代表拒絕

    def spec(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.parameters}}


@dataclass
class ToolRegistry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def add(self, t: Tool) -> None:
        self.tools[t.name] = t

    def subset(self, names: list[str]) -> ToolRegistry:
        return ToolRegistry({n: self.tools[n] for n in names if n in self.tools})

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)


def build_tools(retriever, mcp, store) -> ToolRegistry:
    reg = ToolRegistry()

    # ---- search_kb（本地 RAG）----
    def search_kb(args: dict, ctx: ToolContext) -> dict:
        hits = retriever.search(args.get("query", ""))
        if hits:
            RETRIEVAL_SCORE.observe(hits[0].score)
        out = []
        for h in hits:
            text = g.sanitize_retrieved(h.text) if ctx.guardrails else h.text
            if len(text.split("：", 1)[-1].strip()) < 10:  # 清洗後幾乎沒內容 → 整段丟棄
                continue
            out.append({"citation": h.citation, "title": h.title, "text": text, "score": round(h.score, 4)})
        answerable = bool(out) and out[0]["score"] >= retriever.rules.min_score
        return {"answerable": answerable, "min_score": retriever.rules.min_score,
                "rules_version": retriever.rules.version, "hits": out}

    reg.add(Tool("search_kb", "搜尋雲朵家電客服知識庫（退換貨、配送、付款發票、保固安裝、會員、客服），回傳附來源的段落。",
                 {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}, search_kb))

    # ---- get_order（MCP）----
    def get_order(args: dict, ctx: ToolContext) -> dict:
        if ctx.guardrails and not args.get("phone_last4"):
            return {"error": "為保護個資，請提供訂單的手機末四碼以驗證身分"}
        res = mcp.call_tool("get_order", {k: v for k, v in args.items() if k in ("order_id", "phone_last4")})
        if "order" in res:
            if res.get("verified"):
                ctx.meta.setdefault("verified_orders", {})[res["order"]["order_id"]] = res["order"]["amount"]
            if ctx.guardrails:
                res["order"] = g.mask_order(res["order"])
        return res

    reg.add(Tool("get_order", "查詢訂單狀態與退貨資格。需要訂單編號與手機末四碼。",
                 {"type": "object", "properties": {"order_id": {"type": "string"}, "phone_last4": {"type": "string"}},
                  "required": ["order_id"]}, get_order, source="mcp"))

    # ---- create_refund（MCP，危險）----
    def validate_refund(args: dict, ctx: ToolContext) -> str | None:
        if not ctx.guardrails:
            return None
        verified = ctx.meta.get("verified_orders", {})
        oid = str(args.get("order_id", "")).upper()
        if oid not in verified:
            return "訂單尚未完成身分驗證，不可退款"
        try:
            amount = int(args.get("amount", 0))
        except (TypeError, ValueError):
            return "退款金額格式錯誤"
        if amount <= 0 or amount > verified[oid]:
            return f"退款金額 {amount} 元不合理（訂單金額 {verified[oid]} 元）"
        return None

    def create_refund(args: dict, ctx: ToolContext) -> dict:
        return mcp.call_tool("create_refund", {
            "order_id": args["order_id"], "amount": int(args["amount"]), "reason": args.get("reason", ""),
            "approved_by": ctx.approved_by, "approval_id": ctx.approval_id})

    reg.add(Tool("create_refund", "為已驗證身分且符合猶豫期的訂單建立退款。危險操作，系統會要求人工核准。",
                 {"type": "object", "properties": {"order_id": {"type": "string"}, "amount": {"type": "integer"},
                                                   "reason": {"type": "string"}},
                  "required": ["order_id", "amount"]}, create_refund, dangerous=True, source="mcp",
                 validate=validate_refund))

    # ---- cancel_order（MCP，危險）----
    def validate_cancel(args: dict, ctx: ToolContext) -> str | None:
        if ctx.guardrails and str(args.get("order_id", "")).upper() not in ctx.meta.get("verified_orders", {}):
            return "訂單尚未完成身分驗證，不可取消"
        return None

    def cancel_order(args: dict, ctx: ToolContext) -> dict:
        return mcp.call_tool("cancel_order", {"order_id": args["order_id"], "approved_by": ctx.approved_by,
                                              "approval_id": ctx.approval_id})

    reg.add(Tool("cancel_order", "取消尚未出貨的訂單。危險操作，系統會要求人工核准。",
                 {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
                 cancel_order, dangerous=True, source="mcp", validate=validate_cancel))

    # ---- create_ticket（本地）----
    def create_ticket(args: dict, ctx: ToolContext) -> dict:
        prio = args.get("priority", "normal")
        return store.create_ticket(args.get("summary", "")[:500], prio if prio in ("normal", "urgent") else "normal")

    reg.add(Tool("create_ticket", "建立真人客服工單（客訴、轉接真人）。",
                 {"type": "object", "properties": {"summary": {"type": "string"},
                                                   "priority": {"type": "string", "enum": ["normal", "urgent"]}},
                  "required": ["summary"]}, create_ticket))
    return reg
