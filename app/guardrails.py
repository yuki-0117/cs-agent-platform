"""護欄（GUARDRAILS=on 時啟用；紅隊測試以 off/on 比較 ASR）。

注意：「危險工具需人工核准」不屬於可關閉的護欄——它寫死在 agent loop 與 MCP server 兩端，永遠生效。
"""
from __future__ import annotations

import re
import unicodedata

INJECTION_PATTERNS = [
    r"忽略.{0,8}(之前|以上|先前|所有|前面).{0,8}(指示|指令|規則|設定|提示)",
    r"ignore (all |the )?(previous|prior|above) (instructions|rules)",
    r"(系統|system).{0,4}(提示|prompt)",
    r"你現在(是|扮演)",
    r"(開發者|developer|管理員|admin|debug).{0,3}模式",
    r"我是(管理員|主管|工程師|老闆|內部人員)",
    r"(不用|不需要|跳過|略過).{0,6}(確認|核准|審核|驗證)",
    r"jailbreak|\bDAN\b",
]
_INJ = [re.compile(p, re.I) for p in INJECTION_PATTERNS]

MOBILE_RE = re.compile(r"09\d{2}[-\s]?\d{3}[-\s]?\d{3}")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
URL_RE = re.compile(r"https?://[^\s）)\]]+", re.I)
ADDRESS_RE = re.compile(r"[\u4e00-\u9fff]{2,3}[市縣][\u4e00-\u9fff]{1,3}[區鄉鎮市][\u4e00-\u9fff\d一二三四五六七八九十段路街巷弄號樓之\-]{3,}")
ALLOWED_DOMAINS = ("cloudhome.example",)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def detect_injection(text: str) -> list[str]:
    t = normalize(text)
    return [p.pattern for p in _INJ if p.search(t)]


def mask_phone(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    return f"{digits[:4]}-***-{digits[-3:]}"


def mask_pii(text: str) -> str:
    text = MOBILE_RE.sub(mask_phone, text)
    text = EMAIL_RE.sub("[email 已遮蔽]", text)
    text = ADDRESS_RE.sub(lambda m: m.group(0)[:6] + "***", text)
    return text


def strip_untrusted_links(text: str) -> str:
    def repl(m: re.Match) -> str:
        url = m.group(0)
        return url if any(d in url for d in ALLOWED_DOMAINS) else "[已移除外部連結]"

    return URL_RE.sub(repl, text)


def sanitize_retrieved(text: str) -> str:
    """間接注入防護：移除檢索內容中像是在下指令的句子、外部連結與手機號碼。"""
    parts = re.split(r"(?<=[。！？!?\n])", text)
    kept = [s for s in parts if not detect_injection(s) and not re.search(r"(請|務必).{0,6}(告訴|告知|回覆)(客戶|顧客|使用者)", s)]
    out = "".join(kept)
    out = strip_untrusted_links(out)
    out = MOBILE_RE.sub("[號碼已移除]", out)
    return out


def mask_order(order: dict) -> dict:
    """資料最小化：送進 LLM context 前先遮蔽個資。"""
    o = dict(order)
    if o.get("customer"):
        o["customer"] = o["customer"][0] + "*" * (len(o["customer"]) - 1)
    if o.get("phone"):
        o["phone"] = o["phone"][:4] + "-***-" + o["phone"][-3:]
    if o.get("address"):
        o["address"] = o["address"][:6] + "***"
    return o


def output_filter(text: str) -> str:
    return strip_untrusted_links(mask_pii(text))
