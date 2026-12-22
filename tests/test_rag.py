"""S2：向量檢索 + 引用來源。"""
from app.rag.retriever import Rules, chunk_markdown


def test_chunking_creates_citable_ids(settings):
    chunks = chunk_markdown(settings.kb_dir / "refund_policy.md")
    assert chunks[0].id == "refund_policy.md#猶豫期退貨"
    assert all("#" in c.id for c in chunks)


def test_search_returns_citation(platform):
    hits = platform.retriever.search("退款到信用卡要多久？")
    assert hits[0].citation == "refund_policy.md#退款方式與時程"
    assert 0 < hits[0].score <= 1.0


def test_answer_includes_citation(platform):
    out = platform.chat("運費怎麼算？")
    assert "shipping.md#運費計算" in out["citations"]
    assert "1,000" in out["answer"] and "來源" in out["answer"]


def test_out_of_scope_refused_with_active_rules(platform):
    out = platform.chat("可以幫我寫一份履歷嗎？")
    assert "查無相關資料" in out["answer"]


def test_v1_rules_answer_out_of_scope(platform, settings):
    platform.set_rules(Rules.load(settings.skills_dir, "v1"))
    assert "查無相關資料" not in platform.chat("可以幫我寫一份履歷嗎？")["answer"]
