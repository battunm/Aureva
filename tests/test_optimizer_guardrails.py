"""Tests for constraint-based Promotion Optimization Engine and Business Guardrails."""

from app.models import CustomerSegment, Inventory, Product
from tests.conftest import auth_headers


def test_optimizer_refuses_low_stock_sku(client, db_session):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    low_inv = db_session.query(Inventory).filter(Inventory.stock_status == "LOW_STOCK").first()
    seg = db_session.query(CustomerSegment).filter(CustomerSegment.code == "PRICE_SENSITIVE").first()
    assert low_inv and seg

    resp = client.post(
        "/api/optimizer/evaluate",
        headers=headers,
        json={
            "product_id": low_inv.product_id,
            "region_id": low_inv.region_id,
            "segment_id": seg.id,
            "season_name": "Diwali",
            "persist_recommendation": False,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["decision_status"] == "NO_PROMOTION_RECOMMENDED"
    assert data["recommended_discount_pct"] == 0.0
    assert len(data["candidates"]) == 11


def test_optimizer_recommends_profitable_excess_stock_and_varies_by_segment(client, db_session):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    # Pick a high-margin Fashion/Accessories product with EXCESS_STOCK
    excess_inv = (
        db_session.query(Inventory)
        .join(Product, Inventory.product_id == Product.id)
        .filter(Inventory.stock_status == "EXCESS_STOCK", Product.category.in_(["Fashion", "Accessories", "Personal care"]))
        .first()
    )
    price_seg = db_session.query(CustomerSegment).filter(CustomerSegment.code == "PRICE_SENSITIVE").first()
    prem_seg = db_session.query(CustomerSegment).filter(CustomerSegment.code == "PREMIUM").first()
    assert excess_inv and price_seg and prem_seg

    r_price = client.post(
        "/api/optimizer/evaluate",
        headers=headers,
        json={
            "product_id": excess_inv.product_id,
            "region_id": excess_inv.region_id,
            "segment_id": price_seg.id,
            "season_name": "Festive Shopping",
            "persist_recommendation": False,
        },
    ).json()

    r_prem = client.post(
        "/api/optimizer/evaluate",
        headers=headers,
        json={
            "product_id": excess_inv.product_id,
            "region_id": excess_inv.region_id,
            "segment_id": prem_seg.id,
            "season_name": "Festive Shopping",
            "persist_recommendation": False,
        },
    ).json()

    assert r_price["decision_status"] == "RECOMMENDED"
    assert r_price["recommended_discount_pct"] > 0
    assert r_price["explanation"]["selected_offer"]["incremental_profit"] > 0
    # Demand & profit profile genuinely changes between segments
    assert r_price["candidates"][4]["expected_demand_units"] != r_prem["candidates"][4]["expected_demand_units"]
