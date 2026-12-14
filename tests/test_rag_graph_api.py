"""Tests for RAG chunking, TF-IDF retrieval, Knowledge Graph relevance, Assistant edge cases, and UI."""

from app.models import CustomerSegment, KnowledgeChunk, Product, Region
from tests.conftest import auth_headers


def test_rag_chunking_strategies_and_sample_question_completeness(client, db_session):
    strategies = {row[0] for row in db_session.query(KnowledgeChunk.chunk_strategy).distinct().all()}
    assert "section" in strategies
    assert "sliding_overlap" in strategies

    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    resp = client.post(
        "/api/assistant/query",
        headers=headers,
        json={"query": "What are the minimum gross margin and low-stock guardrails for Diwali promotions?"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["blocked"] is False
    assert data["insufficient_evidence"] is False
    assert len(data["citations"]) >= 2

    # Ensure complete policy sections are rendered without mid-sentence sliding-window clipping
    assert "Minimum Gross Margin Protection" in data["answer"]
    assert "explicit Excess Stock Clearance override reduces the floor to 5% on overstocked SKUs." in data["answer"]
    assert "Inventory & Stockout Prevention Guardrails" in data["answer"]
    assert "NO PROMOTION RECOMMENDED." in data["answer"]
    for cit in data["citations"]:
        assert not cit["section_heading"].startswith("Window ")
        assert cit["similarity_score"] >= 0.08
        assert cit["excerpt"].rstrip().endswith(".")

    # Graph facts for Diwali margin/low-stock must relate to Diwali and not arbitrary unrelated segments
    assert len(data["graph_facts"]) >= 1
    assert any("Diwali" in f for f in data["graph_facts"])


def test_manual_question_and_focused_graph_relevance(client, db_session):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    resp = client.post(
        "/api/assistant/query",
        headers=headers,
        json={"query": "Should we run a discount on Smartphones in Mumbai for Premium customers?"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["blocked"] is False
    assert data["insufficient_evidence"] is False
    assert any("Premium customers" in f or "Mumbai" in f or "Smartphones" in f for f in data["graph_facts"])
    # Stopword 'customers' must NOT drag unrelated segments like Inactive or Loyal customers into graph facts
    assert not any("Inactive customers" in f or "Loyal customers" in f for f in data["graph_facts"])

    # Focused SKU + City + Segment query binds graph facts and optimizer context to those exact selections
    prod = db_session.query(Product).first()
    reg = db_session.query(Region).filter(Region.code == "BLR").first()
    seg = db_session.query(CustomerSegment).filter(CustomerSegment.code == "LOYAL").first()
    focused = client.post(
        "/api/assistant/query",
        headers=headers,
        json={
            "query": "Evaluate promotion viability for this selection",
            "product_id": prod.id,
            "region_id": reg.id,
            "segment_id": seg.id,
        },
    )
    assert focused.status_code == 200
    f_data = focused.json()
    assert "focused_optimization" in f_data["live_context"]
    assert any(prod.sku in f or reg.city_name in f or seg.name in f for f in f_data["graph_facts"])


def test_assistant_insufficient_evidence_and_empty_validation(client):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")

    # Empty / too-short input rejected cleanly (422)
    empty_resp = client.post("/api/assistant/query", headers=headers, json={"query": ""})
    assert empty_resp.status_code == 422

    # Unrelated out-of-domain query returns insufficient_evidence=True instead of fabricating policy/graph links
    oos = client.post(
        "/api/assistant/query",
        headers=headers,
        json={"query": "What is the weather in Tokyo today?"},
    )
    assert oos.status_code == 200
    oos_data = oos.json()
    assert oos_data["blocked"] is False
    assert oos_data["insufficient_evidence"] is True
    assert oos_data["citations"] == []
    assert oos_data["graph_facts"] == []
    assert "insufficient local evidence" in oos_data["answer"].lower()


def test_knowledge_graph_and_dashboard_and_frontend(client):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")

    g_resp = client.get("/api/knowledge/graph?q=Mumbai+Electronics+Diwali", headers=headers)
    assert g_resp.status_code == 200
    g_data = g_resp.json()
    assert g_data["meta"]["node_count"] > 10
    assert g_data["meta"]["edge_count"] > 10

    ov = client.get("/api/dashboard/overview", headers=headers)
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["kpis"]["total_customers"] == 5000
    assert ov_data["kpis"]["total_transactions"] == 30000
    assert "synthetic" in ov_data["forecast_vs_realized_notice"].lower()

    html = client.get("/")
    assert html.status_code == 200
    assert "Aureva" in html.text
    assert "Clarity for every retail decision." in html.text
    assert "PromoSync AI" not in html.text
    assert 'id="ast-submit-btn"' in html.text
    assert 'id="assistant-error"' in html.text
