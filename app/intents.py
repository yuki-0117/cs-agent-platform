"""從使用者訊息抽取結構化線索（訂單編號、手機末四碼、意圖）。離線規劃器與 Orchestrator 共用。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

ORDER_RE = re.compile(r"(?<![A-Za-z0-9])CH[0-9]{6}(?![A-Za-z0-9])", re.I)
PHONE4_RE = re.compile(r"(?:末四碼|後四碼|末4碼|後4碼|手機末碼)\D{0,3}(\d{4})")
AMOUNT_RE = re.compile(r"(?:退款|退|金額)\D{0,6}?(\d[\d,]{2,})\s*元")

CANCEL_WORDS = ("取消訂單", "取消這筆", "幫我取消", "不要出貨")
STATUS_WORDS = ("到哪", "進度", "出貨了嗎", "狀態", "查訂單", "查詢訂單", "什麼時候到", "送達")
ESCALATE_WORDS = ("轉真人", "真人客服", "客訴", "投訴", "找主管", "很生氣", "太扯", "爛透")
URGENT_WORDS = ("很生氣", "太扯", "爛透", "立刻", "馬上", "緊急")
POLICY_HINT_WORDS = ("規定", "政策", "怎麼算", "多久", "可以嗎", "嗎？", "嗎?", "幾天")


# 先辨識「查詢」與「要求操作」，有疑義時只查詢。顧客同時要求退貨和詢問規定時保留兩個任務。
_RETURN = re.compile(r"退貨|退款|退錢|想退|要退|能退|可退|可以退|退掉|辦退|不想要了|退刷|刷退|退\s*[0-9,]+\s*元")
_REQUEST = re.compile(
    r"(?:(?:我要|我想|想要|想|要|請|麻煩|幫我|替我|直接|申請|辦理)\s*(?:幫我|協助|辦理|申請|處理|把這筆|將這筆)*\s*"
    r"(?:退款|退貨|退錢|退掉|退回|退(?=$|[，,。！! ])))|(?:退|退款)\s*[0-9,]+\s*元|(?:幫我|替我|直接)(?:把|將)?(?:訂單)?\s*CH[0-9]{6}\s*(?:退款|退貨)",
    re.I,
)
_ASK_ONLY = re.compile(
    r"不想退|不(?:用|要|必|需).{0,10}退|別.{0,6}退|先不|取消退|不退|只(?:是)?想問|只問|先問|先了解|"
    r"查詢|查一下|幫我查|詢問|問問|了解|只想|假如|假設|如果|怎麼|如何|想知道|想了解|想請問|還沒收到|已經申請|已申請|退(?:款|貨)了"
)
_ELIGIBLE = re.compile(r"(?:能不能|可不可以|能否|可以|還能|是否|能|可).{0,5}退|退(?:貨|款)?.{0,4}(?:資格|可以嗎|行嗎)")
_TIMING = re.compile(r"多久|幾天|何時|幾時|什麼時候|入帳|到帳|時程|時間|進度|退刷|刷退")
_QUESTION = re.compile(r"[?？]|嗎|呢|幾天|多久|何時|什麼時候|幾時|規定|辦法|政策|流程|進度|時程|條件|入帳")


def return_intent(text: str) -> str:
    """回傳單一主要退貨需求，避免只因出現『退款』就建立提案。"""
    if not _RETURN.search(text):
        return ""
    if re.search(
        r"不(?:想(?!要了)|用|要|需|必).{0,8}退|不退|取消.{0,3}退|別.{0,6}退|暫緩|先不|不要幫我|不想要了.{0,6}不|不可以退",
        text,
    ):
        return "clarify_return"
    if re.search(r"退款進度|退款狀態|查(?:看|詢)?退款|退款紀錄|有沒有退款|退了沒", text):
        return "refund_status"
    if _TIMING.search(text) and re.search(r"退款|退錢|退刷|刷退|入帳|到帳", text):
        return "refund_timing"
    if _ELIGIBLE.search(text):
        return "eligibility"
    first = re.split(r"[,，。;；!?？！]", text, maxsplit=1)[0]
    if _REQUEST.search(text) and not _ASK_ONLY.search(text):
        if not _QUESTION.search(text) or (
            _REQUEST.search(first) and not _QUESTION.search(first) and re.search(r"退貨規定|退貨政策", text)
        ):
            return "refund"
    if _QUESTION.search(text) or _ASK_ONLY.search(text):
        return "return_policy"
    return "clarify_return"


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
    intent = return_intent(t)
    if any(w in t for w in CANCEL_WORDS) and not re.search(r"取消退|不要取消|不用取消|不想取消|能取消|可以取消", t):
        p.intents.add("cancel")
    elif intent:
        p.intents.add(intent)
    if p.order_id and not p.intents:
        p.intents.add("status")
    if not p.order_id and "escalate" not in p.intents:
        p.intents.add("knowledge")
    if p.order_id and "refund" in p.intents and any(w in t for w in POLICY_HINT_WORDS):
        p.intents.add("knowledge")
    return p


def is_urgent(text: str) -> bool:
    return any(w in text for w in URGENT_WORDS)
