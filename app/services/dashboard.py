"""Real database-derived executive dashboard KPIs and operational risk summary."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (
    AuditLog,
    Campaign,
    Customer,
    CustomerSegment,
    HistoricalPromotion,
    Inventory,
    LiveUpdateEvent,
    ModelMetadata,
    Product,
    PromotionRecommendation,
    Region,
    Transaction,
)


def get_dashboard_overview(db: Session) -> dict:
    """Compute live KPIs strictly from database records (distinguishing synthetic forecasts vs realized history)."""
    total_customers = db.query(func.count(Customer.id)).scalar() or 0
    total_products = db.query(func.count(Product.id)).scalar() or 0
    total_regions = db.query(func.count(Region.id)).scalar() or 0
    total_transactions = db.query(func.count(Transaction.id)).scalar() or 0
    historical_tx_revenue = float(db.query(func.coalesce(func.sum(Transaction.revenue), 0.0)).scalar() or 0.0)
    historical_promo_profit = float(db.query(func.coalesce(func.sum(HistoricalPromotion.realized_profit), 0.0)).scalar() or 0.0)

    total_physical = int(db.query(func.coalesce(func.sum(Inventory.physical_stock), 0)).scalar() or 0)
    total_reserved = int(db.query(func.coalesce(func.sum(Inventory.reserved_stock), 0)).scalar() or 0)
    low_stock_count = db.query(func.count(Inventory.id)).filter(Inventory.stock_status == "LOW_STOCK").scalar() or 0
    excess_stock_count = db.query(func.count(Inventory.id)).filter(Inventory.stock_status == "EXCESS_STOCK").scalar() or 0
    healthy_stock_count = db.query(func.count(Inventory.id)).filter(Inventory.stock_status == "HEALTHY").scalar() or 0

    pending_campaigns = db.query(func.count(Campaign.id)).filter(Campaign.status == "PENDING_APPROVAL").scalar() or 0
    approved_campaigns = db.query(func.count(Campaign.id)).filter(Campaign.status == "APPROVED").scalar() or 0
    projected_approved_profit = float(
        db.query(func.coalesce(func.sum(Campaign.forecast_incremental_profit), 0.0))
        .filter(Campaign.status == "APPROVED")
        .scalar()
        or 0.0
    )
    projected_approved_revenue = float(
        db.query(func.coalesce(func.sum(Campaign.forecast_revenue), 0.0))
        .filter(Campaign.status == "APPROVED")
        .scalar()
        or 0.0
    )

    rec_recommended = (
        db.query(func.count(PromotionRecommendation.id))
        .filter(PromotionRecommendation.decision_status == "RECOMMENDED")
        .scalar()
        or 0
    )
    rec_blocked = (
        db.query(func.count(PromotionRecommendation.id))
        .filter(PromotionRecommendation.decision_status == "NO_PROMOTION_RECOMMENDED")
        .scalar()
        or 0
    )

    # Regional inventory & revenue breakdown
    reg_rows = (
        db.query(
            Region.id,
            Region.city_name,
            Region.code,
            Region.base_demand_index,
            func.coalesce(func.sum(Inventory.physical_stock), 0),
            func.coalesce(func.sum(Inventory.reserved_stock), 0),
        )
        .join(Inventory, Region.id == Inventory.region_id)
        .group_by(Region.id)
        .order_by(Region.city_name.asc())
        .all()
    )
    regional_summary = [
        {
            "region_id": r_id,
            "city_name": city,
            "code": code,
            "base_demand_index": d_idx,
            "physical_stock": int(phys),
            "reserved_stock": int(res),
        }
        for r_id, city, code, d_idx, phys, res in reg_rows
    ]

    # Category revenue breakdown from realized synthetic transactions
    cat_rows = (
        db.query(Product.category, func.coalesce(func.sum(Transaction.revenue), 0.0), func.coalesce(func.sum(Transaction.quantity), 0))
        .join(Transaction, Product.id == Transaction.product_id)
        .group_by(Product.category)
        .order_by(func.sum(Transaction.revenue).desc())
        .all()
    )
    category_performance = [
        {"category": cat, "historical_revenue": round(float(rev), 2), "units_sold": int(units)}
        for cat, rev, units in cat_rows
    ]

    # Active ML model snippet
    active_model = (
        db.query(ModelMetadata)
        .filter(ModelMetadata.is_active.is_(True))
        .order_by(ModelMetadata.id.desc())
        .first()
    )

    # Recent events & top recommendations
    events = db.query(LiveUpdateEvent).order_by(LiveUpdateEvent.id.desc()).limit(10).all()
    top_recs = (
        db.query(PromotionRecommendation, Product, Region, CustomerSegment)
        .join(Product, PromotionRecommendation.product_id == Product.id)
        .join(Region, PromotionRecommendation.region_id == Region.id)
        .join(CustomerSegment, PromotionRecommendation.segment_id == CustomerSegment.id)
        .order_by(PromotionRecommendation.computed_at.desc())
        .limit(12)
        .all()
    )

    security_blocks = db.query(func.count(AuditLog.id)).filter(AuditLog.severity == "SECURITY_BLOCK").scalar() or 0

    return {
        "kpis": {
            "total_customers": total_customers,
            "total_products": total_products,
            "total_regions": total_regions,
            "total_transactions": total_transactions,
            "historical_tx_revenue": round(historical_tx_revenue, 2),
            "historical_promo_profit": round(historical_promo_profit, 2),
            "total_physical_stock": total_physical,
            "total_reserved_stock": total_reserved,
            "low_stock_skus": low_stock_count,
            "excess_stock_skus": excess_stock_count,
            "healthy_stock_skus": healthy_stock_count,
            "pending_campaigns": pending_campaigns,
            "approved_campaigns": approved_campaigns,
            "projected_approved_revenue_synthetic": round(projected_approved_revenue, 2),
            "projected_approved_incremental_profit_synthetic": round(projected_approved_profit, 2),
            "recommendations_approved_feasible": rec_recommended,
            "recommendations_refused_guardrail": rec_blocked,
            "security_blocks_count": security_blocks,
        },
        "forecast_vs_realized_notice": (
            "Projected campaign revenue and incremental profit are synthetic ML forecasts (7-day horizon). "
            "Historical transaction revenue reflects pre-campaign synthetic retail history; approved campaigns show realized_units=null until post-campaign fulfillment."
        ),
        "model_summary": (
            {
                "model_version": active_model.model_version,
                "test_mae": active_model.test_mae,
                "test_r2": active_model.test_r2,
                "baseline_r2": active_model.baseline_r2,
            }
            if active_model
            else None
        ),
        "regional_summary": regional_summary,
        "category_performance": category_performance,
        "recent_events": [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "summary": ev.summary,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in events
        ],
        "recent_recommendations": [
            {
                "id": rec.id,
                "product_id": prod.id,
                "sku": prod.sku,
                "product_name": prod.name,
                "category": prod.category,
                "region_id": reg.id,
                "city_name": reg.city_name,
                "segment_id": seg.id,
                "segment_name": seg.name,
                "decision_status": rec.decision_status,
                "recommended_discount_pct": rec.recommended_discount_pct,
                "expected_incremental_profit": rec.expected_incremental_profit,
                "gross_margin_pct": rec.gross_margin_pct,
                "sellable_inventory_budget": rec.sellable_inventory_budget,
                "risk_level": rec.risk_level,
                "rationale_summary": rec.rationale_summary,
                "computed_at": rec.computed_at.isoformat(),
            }
            for rec, prod, reg, seg in top_recs
        ],
    }
