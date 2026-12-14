"""Promotion optimization and recommendation endpoints."""

import json
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import CustomerSegment, Product, PromotionRecommendation, Region, User
from app.schemas import OptimizeRequest
from app.security import get_current_user, log_audit
from app.services.optimizer import evaluate_promotion_candidates


router = APIRouter(prefix="/api/optimizer", tags=["Promotion Optimizer"])


@router.post("/evaluate")
def run_optimizer(
    payload: OptimizeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        result = evaluate_promotion_candidates(
            db,
            product_id=payload.product_id,
            region_id=payload.region_id,
            segment_id=payload.segment_id,
            season_name=payload.season_name,
            marketing_cost=payload.marketing_cost,
            start_date=payload.start_date,
            allow_clearance=payload.allow_clearance,
            persist_recommendation=payload.persist_recommendation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="OPTIMIZER_EVALUATED",
        entity_type="optimizer",
        entity_id=f"{payload.product_id}-{payload.region_id}-{payload.segment_id}",
        details={
            "decision_status": result["decision_status"],
            "recommended_discount_pct": result["recommended_discount_pct"],
        },
    )
    return result


@router.get("/recommendations")
def list_recommendations(
    decision_status: str | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=200),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = (
        db.query(PromotionRecommendation, Product, Region, CustomerSegment)
        .join(Product, PromotionRecommendation.product_id == Product.id)
        .join(Region, PromotionRecommendation.region_id == Region.id)
        .join(CustomerSegment, PromotionRecommendation.segment_id == CustomerSegment.id)
    )
    if decision_status:
        q = q.filter(PromotionRecommendation.decision_status == decision_status)

    rows = q.order_by(PromotionRecommendation.computed_at.desc()).limit(limit).all()
    return [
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
            "season_name": rec.season_name,
            "decision_status": rec.decision_status,
            "recommended_discount_pct": rec.recommended_discount_pct,
            "expected_demand_units": rec.expected_demand_units,
            "conservative_demand_units": rec.conservative_demand_units,
            "sellable_inventory_budget": rec.sellable_inventory_budget,
            "expected_fulfilled_units": rec.expected_fulfilled_units,
            "expected_revenue": rec.expected_revenue,
            "expected_incremental_profit": rec.expected_incremental_profit,
            "gross_margin_pct": rec.gross_margin_pct,
            "risk_level": rec.risk_level,
            "rationale_summary": rec.rationale_summary,
            "explanation": json.loads(rec.explanation_json),
            "computed_at": rec.computed_at.isoformat(),
        }
        for rec, prod, reg, seg in rows
    ]
