"""Model loader and demand prediction interface with conservative residual bounds."""

from dataclasses import dataclass
import json
from pathlib import Path
import joblib
import pandas as pd
from sqlalchemy.orm import Session

from app.config import settings
from app.ml.trainer import ALL_FEATURES, train_and_persist_model
from app.models import ModelMetadata


_CACHED_ARTIFACT: dict | None = None


def load_model_artifact(db: Session | None = None, force_reload: bool = False) -> dict:
    """Load persisted joblib model from disk (trains only if missing)."""
    global _CACHED_ARTIFACT
    if _CACHED_ARTIFACT is not None and not force_reload:
        return _CACHED_ARTIFACT

    model_file = Path(settings.model_path)
    if not model_file.exists():
        if db is None:
            raise RuntimeError("Saved ML model not found and no DB session provided to train it.")
        train_and_persist_model(db, force_retrain=True)

    _CACHED_ARTIFACT = joblib.load(model_file)
    return _CACHED_ARTIFACT


def clear_model_cache() -> None:
    global _CACHED_ARTIFACT
    _CACHED_ARTIFACT = None


@dataclass
class DemandForecast:
    expected_units: float
    conservative_units: float
    residual_offset_used: float
    model_version: str


def predict_campaign_demand_batch(features_list: list[dict], db: Session | None = None) -> list[DemandForecast]:
    """Predict 7-day demand for a batch of candidate discount feature dicts."""
    artifact = load_model_artifact(db=db)
    pipeline = artifact["pipeline"]
    val_p80 = float(artifact["val_residual_p80"])
    version = str(artifact["model_version"])

    df = pd.DataFrame(features_list)[ALL_FEATURES]
    preds = pipeline.predict(df)

    results: list[DemandForecast] = []
    for raw_pred in preds:
        expected = max(0.0, round(float(raw_pred), 2))
        # Empirical validation-residual conservative bound (NOT a calibrated probability)
        conservative = max(0.0, round(expected - val_p80, 2))
        results.append(
            DemandForecast(
                expected_units=expected,
                conservative_units=conservative,
                residual_offset_used=round(val_p80, 2),
                model_version=version,
            )
        )
    return results


def get_model_evaluation_report(db: Session) -> dict:
    """Return active model metadata, genuine held-out metrics, and global feature importances."""
    meta = db.query(ModelMetadata).filter(ModelMetadata.is_active.is_(True)).order_by(ModelMetadata.id.desc()).first()
    if not meta:
        train_and_persist_model(db, force_retrain=True)
        meta = db.query(ModelMetadata).filter(ModelMetadata.is_active.is_(True)).order_by(ModelMetadata.id.desc()).first()

    assert meta is not None
    mae_improvement_pct = (
        round(((meta.baseline_mae - meta.test_mae) / meta.baseline_mae) * 100.0, 1)
        if meta.baseline_mae > 0
        else 0.0
    )
    return {
        "model_name": meta.model_name,
        "model_version": meta.model_version,
        "algorithm": meta.algorithm,
        "horizon_days": meta.horizon_days,
        "splits": {
            "method": "Chronological split (earliest 70% train / middle 15% validation / latest 15% held-out test)",
            "train_records": meta.train_records,
            "val_records": meta.val_records,
            "test_records": meta.test_records,
        },
        "held_out_test_metrics": {
            "mae": meta.test_mae,
            "rmse": meta.test_rmse,
            "r2": meta.test_r2,
        },
        "historical_baseline_metrics": {
            "description": "Previous 7-day units * regional demand index * seasonal multiplier",
            "mae": meta.baseline_mae,
            "rmse": meta.baseline_rmse,
            "r2": meta.baseline_r2,
            "mae_improvement_pct": mae_improvement_pct,
        },
        "uncertainty_estimation": {
            "val_residual_p80": meta.val_residual_p80,
            "val_residual_p90": meta.val_residual_p90,
            "disclaimer": (
                "Conservative demand uses empirical 80th-percentile downward validation residual "
                "(expected - p80_overprediction). This is an empirical heuristic bound, not a calibrated probability."
            ),
        },
        "global_feature_importances": json.loads(meta.feature_importance_json),
        "feature_importance_disclaimer": (
            "Feature importances reflect global impurity reduction across the Random Forest ensemble "
            "and must not be interpreted as guaranteed causal explanations for individual predictions."
        ),
        "trained_at": meta.trained_at.isoformat(),
    }
