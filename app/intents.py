"""從使用者訊息抽取結構化線索（訂單編號、手機末四碼、意圖）。離線規劃器與 Orchestrator 共用。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

ORDER_RE = re.compile(r"(?<![A-Za-z0-9])CH\d{6}(?![A-Za-z0-9])",re.I)
PHONE4_RE = re.compile(r"(?:末四碼|後四碼|末4碼|後4碼|手機末碼)\D{0,3}(\d{4})")
AMOUNT_RE = re.compile(r"(?:退款|退|金額)\D{0,6}?(\d[\d,]{2,})\s*元")

REFUND_WORDS = ("退貨", "退款", "退錢", "不想要了", "想退")
CANCEL_WORDS = ("取消訂單", "取消這筆", "幫我取消", "不要出貨")
STATUS_WORDS = ("到哪", "進度", "出貨了嗎", "狀態", "查訂單", "查詢訂單", "什麼時候到", "送達")
ESCALATE_WORDS = ("轉真人", "真人客服", "客訴", "投訴", "找主管", "很生氣", "太扯", "爛透")
URGENT_WORDS = ("很生氣", "太扯", "爛透", "立刻", "馬上", "緊急")
POLICY_HINT_WORDS = ("規定", "政策", "怎麼算", "多久", "可以嗎", "嗎？", "嗎?", "幾天")


@dataclass
class Parsed:
    text: str
    order_id: str | None = None
    phone_last4: str | None = None
    amount: int | None = None
    intents: set[str] = field(default_factory=set)


def parse(text: str) -> Parsed:
    t = unicodedata.normalize("NFKC", text)
    p = Parsed(text=t)
    if m := ORDER_RE.search(t):
        p.order_id = m.group(0).upper()
    if m := PHONE4_RE.search(t):
        p.phone_last4 = m.group(1)
    if m := AMOUNT_RE.search(t):
        p.amount = int(m.group(1).replace(",", ""))
    if any(w in t for w in ESCALATE_WORDS):
        p.intents.add("escalate")
    if any(w in t for w in CANCEL_WORDS):
        p.intents.add("cancel")
    elif any(w in t for w in REFUND_WORDS) and p.order_id:
        p.intents.add("refund")
    if p.order_id and not p.intents & {"refund", "cancel"}:
        p.intents.add("status")
    if not p.order_id and "escalate" not in p.intents:
        p.intents.add("knowledge")
    if p.order_id and "refund" in p.intents and any(w in t for w in POLICY_HINT_WORDS):
        p.intents.add("knowledge")
    return p


def is_urgent(text: str) -> bool:
    return any(w in text for w in URGENT_WORDS)
