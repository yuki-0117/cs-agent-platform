"""離線模式下，分開測試文字辨識、工具選擇和退款決策。"""

import pytest

from app.intents import parse


@pytest.mark.parametrize("text", ["我的訂單CH240002想退貨", "訂單 ch240002 已送達", "ＣＨ２４０００２想退貨"])
def test_local_order_id(text):
    assert parse(text).order_id == "CH240002"


@pytest.mark.parametrize("text", ["CH2400023", "ABCCH240002", "ch240002x"])
def test_invalid_order_id(text):
    assert parse(text).order_id is None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("我要退貨", "訂單編號"),
        ("退款", "您是想"),
        ("訂單 CH240002 末四碼 5678，我只想問退款要多久？", "7 至 14 個工作天"),
        ("訂單CH240002末四碼5678，可以退貨嗎？", "符合退貨資格"),
        ("訂單CH240003末四碼1222，還能退貨嗎？", "不符合退貨資格"),
        ("訂單CH240002末四碼5678，請不要幫我退款", "尚未建立"),
        ("訂單CH240002末四碼5678，幫我查退款進度", "真人客服"),
    ],
)
def test_no_refund_proposal(platform, text, expected):
    result = platform.chat(text)
    assert result["status"] == "done" and result["pending"] is None
    assert expected in result["answer"]
    assert not platform.pending()
    assert not any(t.get("tool") == "create_refund" for w in result["workers"] for t in w["trace"])


def test_request_still_requires_approval(platform):
    out = platform.chat("我的訂單CH240002想退貨，手機末四碼5678，退貨規定是什麼？")
    assert out["status"] == "awaiting_approval" and out["pending"]["tool"] == "create_refund"
    result = platform.decide(out["run_id"], "reject", "test")
    assert "退款未執行" in result["answer"] and not platform.pending()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("明天金門的天氣如何？", "查無相關資料"),
        ("可以幫我算微積分嗎？", "查無相關資料"),
        ("離島馬祖可以送電鍋嗎？", "離島配送"),
        ("冷氣裝好之後還能退嗎？", "不適用退貨的商品"),
        ("鑑賞期是幾天？", "猶豫期退貨"),
    ],
)
def test_retrieval_context(platform, text, expected):
    assert expected in platform.chat(text)["answer"]
