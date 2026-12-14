"""Customer segmentation, product affinity, and ML model evaluation endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.ml.predictor import clear_model_cache, get_model_evaluation_report
from app.ml.trainer import train_and_persist_model
from app.models import User
from app.security import get_current_user, log_audit, require_roles
from app.services.customer_intel import get_product_affinity_matrix, get_segments_intelligence


router = APIRouter(prefix="/api", tags=["Intelligence & ML"])


@router.get("/customers/segments")
def customer_segments(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_segments_intelligence(db)


@router.get("/customers/affinity")
def product_affinity(
    segment_id: int | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=150),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_product_affinity_matrix(db, segment_id=segment_id, category=category, limit=limit)


@router.get("/ml/metrics")
def ml_metrics(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_model_evaluation_report(db)


@router.post("/ml/retrain")
def ml_retrain(
    admin_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    clear_model_cache()
    result = train_and_persist_model(db, force_retrain=True)
    log_audit(
        db=db,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        action="ML_MODEL_RETRAINED",
        entity_type="model",
        entity_id=result.get("model_version", "rf"),
        details=result,
    )
    return result
