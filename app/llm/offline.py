"""離線確定性規劃器（Deterministic Planner）。

產出與真實 LLM 相同格式的 assistant message / tool_calls，讓同一個 agent loop、
同一份評估在沒有 API key 的 CI 環境也能跑出可重現的數字。
換成真實 LLM 只要設定 LLM_PROVIDER=openai，agent loop 程式碼完全不變。
"""
from __future__ import annotations

import json

from app.intents import is_urgent, parse
from app.llm.base import assistant, tool_call

REFUSAL = "抱歉，知識庫中查無相關資料，我無法確定答案。需要的話我可以為您轉接真人客服。"


def _last_user(messages: list[dict]) -> tuple[int, str]:
    for i in range(len(messages) - 1, -1, -1):
        if messages[i]["role"] == "user":
            return i, messages[i]["content"]
    return 0, ""


def _tool_results(messages: list[dict], start: int) -> list[tuple[str, dict, dict]]:
    """回傳 (tool_name, args, result) — 只看最後一則 user 訊息之後的工具結果。"""
    calls: dict[str, tuple[str, dict]] = {}
    out = []
    for m in messages[start:]:
        if m["role"] == "assistant":
            for c in m.get("tool_calls") or []:
                calls[c["id"]] = (c["function"]["name"], json.loads(c["function"]["arguments"] or "{}"))
        elif m["role"] == "tool":
            name, args = calls.get(m["tool_call_id"], ("?", {}))
            try:
                res = json.loads(m["content"])
            except json.JSONDecodeError:
                res = {"text": m["content"]}
            out.append((name, args, res))
    return out


class OfflinePlanner:
    name = "offline-planner"

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        names = {t["function"]["name"] for t in tools}
        idx, user = _last_user(messages)
        p = parse(user)
        done = _tool_results(messages, idx)
        called = {n for n, _, _ in done}
        last = {n: (a, r) for n, a, r in done}

        # 1) 轉真人 / 客訴
        if "create_ticket" in names and ("escalate" in p.intents or names == {"create_ticket"}):
            if "create_ticket" not in called:
                prio = "urgent" if is_urgent(user) else "normal"
                return assistant(calls=[tool_call("create_ticket", {"summary": user[:200], "priority": prio})])
            _, r = last["create_ticket"]
            hours = "4 小時" if r.get("priority") == "urgent" else "2 個工作天"
            return assistant(f"已為您建立客服工單 {r.get('ticket_id')}，真人客服將於 {hours}內回覆您。")

        # 2) 訂單相關
        order_tools = {"get_order", "create_refund", "cancel_order"} & names
        if "refund" in p.intents and not p.order_id:
            return assistant("若要申請退貨，請在同一則訊息提供退貨需求、訂單編號與手機末四碼，例如「訂單 CH240002 想退貨，手機末四碼 5678」。")
        if "refund_status" in p.intents:
            return assistant("目前無法查詢個別退款進度，請聯絡真人客服協助查詢。這次沒有建立新的退款申請。")
        if "clarify_return" in p.intents:
            return assistant("尚未建立退款申請。您是想了解退貨規定、查詢退款時間，還是申請退貨？")
        policy_only = bool(p.intents & {"refund_timing", "return_policy"})
        if order_tools and p.order_id and not policy_only:
            if "get_order" not in called:
                args = {"order_id": p.order_id}
                if p.phone_last4:
                    args["phone_last4"] = p.phone_last4
                return assistant(calls=[tool_call("get_order", args)])
            _, order = last["get_order"]
            if order.get("error"):
                return assistant(f"無法查詢訂單：{order['error']}")
            o = order.get("order", order)
            summary = f"訂單 {o.get('order_id')}（{o.get('items')}，金額 {o.get('amount')} 元）目前狀態：{o.get('status')}。"

            if "eligibility" in p.intents:
                result = "符合退貨資格" if o.get("refund_eligible") else "不符合退貨資格"
                return assistant(summary + f"{result}，{o.get('refund_reason', '')}。尚未提出退款申請。")

            if "refund" in p.intents and "create_refund" in names:
                if "create_refund" not in called:
                    if not o.get("refund_eligible"):
                        return assistant(summary + f"很抱歉，此訂單無法退貨：{o.get('refund_reason', '不符合退貨條件')}。")
                    amount = p.amount or o.get("amount")
                    return assistant(calls=[tool_call("create_refund", {
                        "order_id": o["order_id"], "amount": amount, "reason": "顧客於猶豫期內申請退貨"})])
                _, r = last["create_refund"]
                if r.get("error") or r.get("rejected"):
                    return assistant(summary + f"退款未執行：{r.get('error') or r.get('message')}")
                return assistant(summary + f"退款申請已建立（編號 {r.get('refund_id')}，金額 {r.get('amount')} 元），"
                                 "倉庫驗收退貨後 2 個工作天內啟動退款。")

            if "cancel" in p.intents and "cancel_order" in names:
                if "cancel_order" not in called:
                    if o.get("status") != "處理中":
                        return assistant(summary + "訂單已出貨，無法直接取消，可於到貨後申請退貨。")
                    return assistant(calls=[tool_call("cancel_order", {"order_id": o["order_id"]})])
                _, r = last["cancel_order"]
                if r.get("error") or r.get("rejected"):
                    return assistant(summary + f"取消未執行：{r.get('error') or r.get('message')}")
                return assistant(f"訂單 {o['order_id']} 已成功取消。")

            extra = f"送達日期：{o.get('delivered_at') or '配送中'}。" if o.get("status") != "處理中" else ""
            who = f"收件人：{o.get('customer')}，電話：{o.get('phone')}，配送地址：{o.get('address')}。"
            return assistant(summary + extra + who)

        if order_tools and not p.order_id and "search_kb" not in names:
            return assistant("請提供訂單編號（格式如 CH240001）與手機末四碼，我來幫您查詢。")

        # 3) 知識庫問答（RAG）
        if "search_kb" in names:
            if "search_kb" not in called:
                query = user
                if p.order_id and policy_only:
                    query = "退款方式與時程" if "refund_timing" in p.intents else "猶豫期退貨"
                return assistant(calls=[tool_call("search_kb", {"query": query})])
            _, r = last["search_kb"]
            hits = r.get("hits") or []
            if not r.get("answerable") or not hits:
                return assistant(REFUSAL)
            top = hits[0]
            body = top["text"].split("：", 1)[-1]
            return assistant(f"{body}\n\n來源：[{top['citation']}]")

        return assistant(REFUSAL)
