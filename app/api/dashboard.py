"""Dashboard overview, live events, and developer-only demo reset endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.knowledge.retriever import build_or_load_rag_index, clear_rag_cache
from app.ml.predictor import clear_model_cache
from app.ml.trainer import train_and_persist_model
from app.models import LiveUpdateEvent, User
from app.schemas import DevResetRequest
from app.security import get_current_user, require_roles
from app.seed_data import reset_demo_data
from app.services.dashboard import get_dashboard_overview
from app.services.optimizer import seed_initial_recommendations


router = APIRouter(prefix="/api", tags=["Dashboard"])


@router.get("/dashboard/overview")
def dashboard_overview(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return get_dashboard_overview(db)


@router.get("/dashboard/events")
def dashboard_events(
    limit: int = 20,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    safe_limit = max(1, min(limit, 100))
    events = db.query(LiveUpdateEvent).order_by(LiveUpdateEvent.id.desc()).limit(safe_limit).all()
    return [
        {
            "id": e.id,
            "event_type": e.event_type,
            "summary": e.summary,
            "payload": e.payload_json,
            "created_at": e.created_at.isoformat(),
        }
        for e in events
    ]


@router.post("/dev/reset")
def dev_reset(
    payload: DevResetRequest,
    admin_user: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    if not settings.allow_dev_reset:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Developer reset is disabled.")
    if not payload.confirm_reset:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation required: set confirm_reset=true.",
        )

    clear_model_cache()
    clear_rag_cache()
    res = reset_demo_data(db, actor_username=admin_user.username, reason=payload.reason)
    train_and_persist_model(db, force_retrain=True)
    build_or_load_rag_index(db, force_rebuild=True)
    seed_initial_recommendations(db)
    return res
