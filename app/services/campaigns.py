"""Campaign lifecycle workflow: proposal, approval with inventory reservation, rejection, cancellation."""

from datetime import datetime, timedelta, timezone
import json
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    Campaign,
    CampaignDecision,
    CampaignReservation,
    CustomerSegment,
    Inventory,
    LiveUpdateEvent,
    Product,
    Region,
    User,
)
from app.schemas import CampaignCreateRequest
from app.security import log_audit
from app.services.guardrails import check_overlapping_campaigns
from app.services.optimizer import evaluate_promotion_candidates, recalculate_recommendations_for_scope


def _next_campaign_code(db: Session) -> str:
    cnt = db.query(func.count(Campaign.id)).scalar() or 0
    return f"CMP-2026-{cnt + 1:03d}"


def create_campaign_proposal(db: Session, payload: CampaignCreateRequest, user: User) -> dict:
    """Validate proposal against ML optimizer & business guardrails, then create PENDING_APPROVAL campaign."""
    eff_end = payload.end_date or (payload.start_date + timedelta(days=settings.campaign_horizon_days - 1))
    if eff_end < payload.start_date:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end_date must be >= start_date.")

    eval_result = evaluate_promotion_candidates(
        db,
        product_id=payload.product_id,
        region_id=payload.region_id,
        segment_id=payload.segment_id,
        season_name=payload.season_name,
        marketing_cost=payload.marketing_cost,
        start_date=payload.start_date,
        allow_clearance=payload.allow_clearance,
        persist_recommendation=False,
    )

    matching = [c for c in eval_result["candidates"] if abs(c["discount_pct"] - payload.discount_pct) < 0.01]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Discount must match one of the supported policy tiers (0% to 50% in 5% increments).",
        )
    chosen = matching[0]
    if payload.discount_pct == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot submit a 0% campaign proposal. Select a valid promotional discount tier.",
        )

    if not chosen["guardrail_passed"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "message": "Campaign blocked by Aureva business guardrails.",
                "violations": chosen["violations"],
                "warnings": chosen["warnings"],
            },
        )

    # Also check overlap against requested custom end_date
    overlapping = check_overlapping_campaigns(
        db, payload.product_id, payload.region_id, payload.start_date, eff_end
    )
    if overlapping:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Overlapping approved campaign exists ({', '.join(c.campaign_code for c in overlapping)}).",
        )

    guardrail_summary = (
        "Passed all business guardrails."
        if not chosen["warnings"]
        else f"Passed with warnings: {'; '.join(chosen['warnings'])}"
    )

    campaign = Campaign(
        campaign_code=_next_campaign_code(db),
        name=payload.name,
        product_id=payload.product_id,
        region_id=payload.region_id,
        segment_id=payload.segment_id,
        season_name=payload.season_name,
        discount_pct=payload.discount_pct,
        marketing_cost=payload.marketing_cost,
        start_date=payload.start_date,
        end_date=eff_end,
        status="PENDING_APPROVAL",
        forecast_expected_units=chosen["expected_demand_units"],
        forecast_conservative_units=chosen["conservative_demand_units"],
        reserved_units=0,
        forecast_revenue=chosen["revenue"],
        forecast_incremental_profit=chosen["incremental_profit"],
        gross_margin_pct=chosen["gross_margin_pct"],
        is_synthetic_forecast=True,
        realized_units=None,
        guardrail_summary=guardrail_summary,
        created_by_id=user.id,
    )
    db.add(campaign)
    db.flush()

    db.add(
        CampaignDecision(
            campaign_id=campaign.id,
            decided_by_id=user.id,
            decision="SUBMITTED",
            reason=payload.rationale or "Submitted from Promotion Optimizer.",
        )
    )
    db.add(
        LiveUpdateEvent(
            event_type="CAMPAIGN_SUBMITTED",
            summary=f"{campaign.campaign_code} ({campaign.discount_pct:.0f}% off) submitted for approval by {user.username}.",
            payload_json=json.dumps({"campaign_id": campaign.id, "campaign_code": campaign.campaign_code}),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="CAMPAIGN_CREATED",
        entity_type="campaign",
        entity_id=campaign.campaign_code,
        details={"discount_pct": campaign.discount_pct, "forecast_incremental_profit": campaign.forecast_incremental_profit},
        commit=False,
    )
    db.commit()
    return serialize_campaign(db, campaign)


def approve_campaign(db: Session, campaign_id: int, reason: str, user: User) -> dict:
    """Approve a PENDING_APPROVAL campaign, enforcing overlap check and optimistic inventory reservation."""
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    if campaign.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot approve campaign in status '{campaign.status}'.",
        )

    overlapping = check_overlapping_campaigns(
        db, campaign.product_id, campaign.region_id, campaign.start_date, campaign.end_date, exclude_campaign_id=campaign.id
    )
    if overlapping:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve: overlapping approved campaign exists ({', '.join(c.campaign_code for c in overlapping)}).",
        )

    inv = (
        db.query(Inventory)
        .filter(Inventory.product_id == campaign.product_id, Inventory.region_id == campaign.region_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inventory record missing.")

    non_target_7d = int(round(inv.avg_daily_non_promo_demand * settings.campaign_horizon_days * 0.8))
    available_for_campaign = max(0, inv.physical_stock - inv.reserved_stock - inv.safety_stock - non_target_7d)
    units_to_reserve = int(min(max(1, round(campaign.forecast_expected_units)), available_for_campaign))
    if available_for_campaign <= 0 or units_to_reserve <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Insufficient sellable inventory to approve and reserve stock for this campaign.",
        )

    # Optimistic locking update on Inventory.version
    expected_ver = inv.version
    updated_rows = (
        db.query(Inventory)
        .filter(Inventory.id == inv.id, Inventory.version == expected_ver)
        .update(
            {
                Inventory.reserved_stock: Inventory.reserved_stock + units_to_reserve,
                Inventory.version: expected_ver + 1,
            },
            synchronize_session=False,
        )
    )
    if updated_rows == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent inventory modification detected during reservation. Please retry.",
        )

    campaign.status = "APPROVED"
    campaign.reserved_units = units_to_reserve
    db.add(
        CampaignReservation(
            campaign_id=campaign.id,
            inventory_id=inv.id,
            reserved_units=units_to_reserve,
            status="ACTIVE",
        )
    )
    db.add(
        CampaignDecision(
            campaign_id=campaign.id,
            decided_by_id=user.id,
            decision="APPROVED",
            reason=reason,
        )
    )
    db.add(
        LiveUpdateEvent(
            event_type="CAMPAIGN_APPROVED",
            summary=f"{campaign.campaign_code} approved ({units_to_reserve} units reserved).",
            payload_json=json.dumps({"campaign_id": campaign.id, "reserved_units": units_to_reserve}),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="CAMPAIGN_APPROVED",
        entity_type="campaign",
        entity_id=campaign.campaign_code,
        details={"reserved_units": units_to_reserve, "reason": reason},
        commit=False,
    )
    db.commit()

    recalculate_recommendations_for_scope(db, product_id=campaign.product_id, region_id=campaign.region_id)
    return serialize_campaign(db, campaign)


def reject_campaign(db: Session, campaign_id: int, reason: str, user: User) -> dict:
    """Reject a PENDING_APPROVAL campaign."""
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    if campaign.status != "PENDING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Only PENDING_APPROVAL campaigns can be rejected (current: '{campaign.status}').",
        )

    campaign.status = "REJECTED"
    db.add(
        CampaignDecision(
            campaign_id=campaign.id,
            decided_by_id=user.id,
            decision="REJECTED",
            reason=reason,
        )
    )
    db.add(
        LiveUpdateEvent(
            event_type="CAMPAIGN_REJECTED",
            summary=f"{campaign.campaign_code} rejected by {user.username}: {reason[:80]}",
            payload_json=json.dumps({"campaign_id": campaign.id}),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="CAMPAIGN_REJECTED",
        entity_type="campaign",
        entity_id=campaign.campaign_code,
        details={"reason": reason},
        commit=False,
    )
    db.commit()
    return serialize_campaign(db, campaign)


def cancel_campaign(db: Session, campaign_id: int, reason: str, user: User) -> dict:
    """Cancel a PENDING_APPROVAL or APPROVED campaign and atomically release any active stock reservation."""
    campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    if campaign.status not in ("PENDING_APPROVAL", "APPROVED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel campaign in status '{campaign.status}'.",
        )

    released_units = 0
    reservation = (
        db.query(CampaignReservation)
        .filter(CampaignReservation.campaign_id == campaign.id, CampaignReservation.status == "ACTIVE")
        .first()
    )
    if reservation:
        inv = db.query(Inventory).filter(Inventory.id == reservation.inventory_id).first()
        if inv:
            released_units = reservation.reserved_units
            inv.reserved_stock = max(0, inv.reserved_stock - released_units)
            inv.version += 1
        reservation.status = "RELEASED"
        reservation.released_at = datetime.now(timezone.utc)

    campaign.status = "CANCELLED"
    campaign.reserved_units = 0
    db.add(
        CampaignDecision(
            campaign_id=campaign.id,
            decided_by_id=user.id,
            decision="CANCELLED",
            reason=reason,
        )
    )
    db.add(
        LiveUpdateEvent(
            event_type="CAMPAIGN_CANCELLED",
            summary=f"{campaign.campaign_code} cancelled by {user.username}; {released_units} reserved units released.",
            payload_json=json.dumps({"campaign_id": campaign.id, "released_units": released_units}),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="CAMPAIGN_CANCELLED",
        entity_type="campaign",
        entity_id=campaign.campaign_code,
        details={"released_units": released_units, "reason": reason},
        commit=False,
    )
    db.commit()

    if released_units > 0:
        recalculate_recommendations_for_scope(db, product_id=campaign.product_id, region_id=campaign.region_id)

    return serialize_campaign(db, campaign)


def serialize_campaign(db: Session, campaign: Campaign) -> dict:
    prod = db.query(Product).filter(Product.id == campaign.product_id).first()
    reg = db.query(Region).filter(Region.id == campaign.region_id).first()
    seg = db.query(CustomerSegment).filter(CustomerSegment.id == campaign.segment_id).first()
    creator = db.query(User).filter(User.id == campaign.created_by_id).first()
    decisions = (
        db.query(CampaignDecision, User.username)
        .join(User, CampaignDecision.decided_by_id == User.id)
        .filter(CampaignDecision.campaign_id == campaign.id)
        .order_by(CampaignDecision.created_at.asc())
        .all()
    )
    return {
        "id": campaign.id,
        "campaign_code": campaign.campaign_code,
        "name": campaign.name,
        "status": campaign.status,
        "product_id": campaign.product_id,
        "product_sku": prod.sku if prod else "",
        "product_name": prod.name if prod else "",
        "category": prod.category if prod else "",
        "region_id": campaign.region_id,
        "city_name": reg.city_name if reg else "",
        "segment_id": campaign.segment_id,
        "segment_name": seg.name if seg else "",
        "season_name": campaign.season_name,
        "discount_pct": campaign.discount_pct,
        "marketing_cost": campaign.marketing_cost,
        "start_date": campaign.start_date.isoformat(),
        "end_date": campaign.end_date.isoformat(),
        "forecast_expected_units": campaign.forecast_expected_units,
        "forecast_conservative_units": campaign.forecast_conservative_units,
        "reserved_units": campaign.reserved_units,
        "forecast_revenue": campaign.forecast_revenue,
        "forecast_incremental_profit": campaign.forecast_incremental_profit,
        "gross_margin_pct": campaign.gross_margin_pct,
        "is_synthetic_forecast": campaign.is_synthetic_forecast,
        "realized_units": campaign.realized_units,
        "guardrail_summary": campaign.guardrail_summary,
        "created_by": creator.username if creator else "",
        "created_at": campaign.created_at.isoformat(),
        "decisions": [
            {
                "decision": d.decision,
                "reason": d.reason,
                "by": uname,
                "at": d.created_at.isoformat(),
            }
            for d, uname in decisions
        ],
    }


def list_campaigns(db: Session, status_filter: str | None = None) -> list[dict]:
    q = db.query(Campaign).order_by(Campaign.id.desc())
    if status_filter:
        q = q.filter(Campaign.status == status_filter)
    return [serialize_campaign(db, c) for c in q.all()]
