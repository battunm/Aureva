"""Tests for campaign approval workflow, inventory reservations, overlap locks, and dynamic recalculation."""

from app.models import CustomerSegment, Inventory, Product
from tests.conftest import auth_headers


def test_campaign_lifecycle_reservation_overlap_and_cancellation(client, db_session):
    mkt_h = auth_headers(client, "marketing", "Market@Promo2026")
    app_h = auth_headers(client, "approver", "Approve@Promo2026")

    # Find an excess-stock high-margin item without existing approved overlap
    inv = (
        db_session.query(Inventory)
        .join(Product, Inventory.product_id == Product.id)
        .filter(
            Inventory.stock_status == "EXCESS_STOCK",
            Inventory.reserved_stock == 0,
            Product.category.in_(["Fashion", "Personal care", "Accessories"]),
        )
        .first()
    )
    seg = db_session.query(CustomerSegment).filter(CustomerSegment.code == "PRICE_SENSITIVE").first()
    assert inv and seg

    # Optimize first to obtain guaranteed feasible discount
    opt = client.post(
        "/api/optimizer/evaluate",
        headers=mkt_h,
        json={
            "product_id": inv.product_id,
            "region_id": inv.region_id,
            "segment_id": seg.id,
            "season_name": "Diwali",
            "start_date": "2026-12-24",
            "persist_recommendation": True,
        },
    ).json()
    assert opt["decision_status"] == "RECOMMENDED"
    disc = opt["recommended_discount_pct"]

    # 1. Propose campaign
    created = client.post(
        "/api/campaigns",
        headers=mkt_h,
        json={
            "name": "Test Diwali Clearance",
            "product_id": inv.product_id,
            "region_id": inv.region_id,
            "segment_id": seg.id,
            "season_name": "Diwali",
            "discount_pct": disc,
            "start_date": "2026-12-24",
            "rationale": "Automated test proposal",
        },
    )
    assert created.status_code == 201, created.text
    camp = created.json()
    assert camp["status"] == "PENDING_APPROVAL"

    # 2. Approve campaign -> reserves stock
    approved = client.post(
        f"/api/campaigns/{camp['id']}/approve",
        headers=app_h,
        json={"reason": "Approved in integration test"},
    )
    assert approved.status_code == 200, approved.text
    app_data = approved.json()
    assert app_data["status"] == "APPROVED"
    assert app_data["reserved_units"] > 0

    db_session.expire_all()
    inv_after_app = db_session.query(Inventory).filter(Inventory.id == inv.id).first()
    assert inv_after_app.reserved_stock == app_data["reserved_units"]

    # 3. Overlapping campaign proposal for same SKU + region + dates must be blocked
    overlap = client.post(
        "/api/campaigns",
        headers=mkt_h,
        json={
            "name": "Overlapping Proposal",
            "product_id": inv.product_id,
            "region_id": inv.region_id,
            "segment_id": seg.id,
            "season_name": "Diwali",
            "discount_pct": disc,
            "start_date": "2026-12-25",
            "rationale": "Should collide",
        },
    )
    assert overlap.status_code in (409, 422)

    # 4. Cancel campaign -> atomically releases reserved stock
    cancelled = client.post(
        f"/api/campaigns/{camp['id']}/cancel",
        headers=app_h,
        json={"reason": "Cancel test releasing reservation"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"
    assert cancelled.json()["reserved_units"] == 0

    db_session.expire_all()
    inv_after_cancel = db_session.query(Inventory).filter(Inventory.id == inv.id).first()
    assert inv_after_cancel.reserved_stock == 0


def test_inventory_optimistic_locking_and_dynamic_recalculation(client, db_session):
    inv_h = auth_headers(client, "inventory", "Stock@Promo2026")
    inv = db_session.query(Inventory).filter(Inventory.reserved_stock == 0).first()
    seg = db_session.query(CustomerSegment).first()

    # Ensure a stored recommendation exists for this (product, region, segment)
    client.post(
        "/api/optimizer/evaluate",
        headers=inv_h,
        json={
            "product_id": inv.product_id,
            "region_id": inv.region_id,
            "segment_id": seg.id,
            "persist_recommendation": True,
        },
    )

    # Stale version must fail with 409
    stale = client.patch(
        f"/api/inventory/{inv.id}",
        headers=inv_h,
        json={"physical_stock": 250, "expected_version": inv.version + 99},
    )
    assert stale.status_code == 409

    # Valid update drops stock to 5 -> LOW_STOCK and recalculates recommendation
    ok = client.patch(
        f"/api/inventory/{inv.id}",
        headers=inv_h,
        json={"physical_stock": 5, "expected_version": inv.version, "note": "Stockout simulation"},
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["stock_status"] == "LOW_STOCK"
    assert data["recalculated_recommendations"] >= 1
