"""Campaign approval workflow and audit log endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AuditLog, User
from app.schemas import CampaignCreateRequest, CampaignDecisionRequest
from app.security import get_current_user, require_roles
from app.services.campaigns import (
    approve_campaign,
    cancel_campaign,
    create_campaign_proposal,
    list_campaigns,
    reject_campaign,
)


router = APIRouter(prefix="/api", tags=["Campaigns & Audit"])


@router.get("/campaigns")
def get_campaigns(
    status: str | None = Query(default=None),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_campaigns(db, status_filter=status)


@router.post("/campaigns", status_code=201)
def submit_campaign(
    payload: CampaignCreateRequest,
    user: User = Depends(require_roles("marketing_manager", "admin")),
    db: Session = Depends(get_db),
):
    return create_campaign_proposal(db, payload, user)


@router.post("/campaigns/{campaign_id}/approve")
def approve(
    campaign_id: int,
    payload: CampaignDecisionRequest,
    user: User = Depends(require_roles("campaign_approver", "admin")),
    db: Session = Depends(get_db),
):
    return approve_campaign(db, campaign_id, payload.reason, user)


@router.post("/campaigns/{campaign_id}/reject")
def reject(
    campaign_id: int,
    payload: CampaignDecisionRequest,
    user: User = Depends(require_roles("campaign_approver", "admin")),
    db: Session = Depends(get_db),
):
    return reject_campaign(db, campaign_id, payload.reason, user)


@router.post("/campaigns/{campaign_id}/cancel")
def cancel(
    campaign_id: int,
    payload: CampaignDecisionRequest,
    user: User = Depends(require_roles("campaign_approver", "marketing_manager", "admin")),
    db: Session = Depends(get_db),
):
    return cancel_campaign(db, campaign_id, payload.reason, user)


@router.get("/audit-logs")
def get_audit_logs(
    severity: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(AuditLog).order_by(AuditLog.id.desc())
    if severity:
        q = q.filter(AuditLog.severity == severity)
    rows = q.limit(limit).all()
    return [
        {
            "id": a.id,
            "actor_username": a.actor_username,
            "actor_role": a.actor_role,
            "action": a.action,
            "entity_type": a.entity_type,
            "entity_id": a.entity_id,
            "severity": a.severity,
            "details": a.details_json,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]
