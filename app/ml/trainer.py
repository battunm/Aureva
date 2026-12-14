"""Reproducible chronological Random Forest demand forecasting training pipeline."""

from datetime import datetime, timezone
import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    CustomerSegment,
    HistoricalPromotion,
    ModelMetadata,
    Product,
    Region,
)


CATEGORICAL_FEATURES = ["category", "segment_code", "region_code", "season_name"]
NUMERIC_FEATURES = [
    "selling_price",
    "unit_cost",
    "base_margin_pct",
    "discount_pct",
    "prev_7d_units",
    "prev_28d_avg_7d_units",
    "regional_demand_index",
    "seasonal_multiplier",
    "affinity_score",
    "hist_campaign_avg_lift",
    "segment_discount_sensitivity",
]
ALL_FEATURES = CATEGORICAL_FEATURES + NUMERIC_FEATURES


def _build_training_dataframe(db: Session) -> pd.DataFrame:
    rows = (
        db.query(
            HistoricalPromotion,
            Product.category,
            Product.selling_price,
            Product.unit_cost,
            CustomerSegment.code.label("segment_code"),
            CustomerSegment.discount_sensitivity.label("segment_discount_sensitivity"),
            Region.code.label("region_code"),
        )
        .join(Product, HistoricalPromotion.product_id == Product.id)
        .join(CustomerSegment, HistoricalPromotion.segment_id == CustomerSegment.id)
        .join(Region, HistoricalPromotion.region_id == Region.id)
        .order_by(HistoricalPromotion.start_date.asc(), HistoricalPromotion.id.asc())
        .all()
    )

    records = []
    for hp, category, selling_price, unit_cost, seg_code, seg_sens, reg_code in rows:
        base_margin = ((selling_price - unit_cost) / selling_price) * 100.0 if selling_price > 0 else 0.0
        records.append(
            {
                "start_date": hp.start_date,
                "category": category,
                "segment_code": seg_code,
                "region_code": reg_code,
                "season_name": hp.season_name,
                "selling_price": float(selling_price),
                "unit_cost": float(unit_cost),
                "base_margin_pct": round(float(base_margin), 3),
                "discount_pct": float(hp.discount_pct),
                "prev_7d_units": float(hp.prev_7d_units),
                "prev_28d_avg_7d_units": float(hp.prev_28d_avg_7d_units),
                "regional_demand_index": float(hp.regional_demand_index),
                "seasonal_multiplier": float(hp.seasonal_multiplier),
                "affinity_score": float(hp.affinity_score),
                "hist_campaign_avg_lift": float(hp.hist_campaign_avg_lift),
                "segment_discount_sensitivity": float(seg_sens),
                "target_7d_units": float(hp.realized_7d_units),
            }
        )

    return pd.DataFrame(records)


def _aggregate_feature_importances(pipeline: Pipeline) -> list[dict]:
    pre: ColumnTransformer = pipeline.named_steps["preprocessor"]
    rf: RandomForestRegressor = pipeline.named_steps["regressor"]
    importances = rf.feature_importances_

    ohe: OneHotEncoder = pre.named_transformers_["cat"]
    cat_names = list(ohe.get_feature_names_out(CATEGORICAL_FEATURES))
    transformed_names = cat_names + NUMERIC_FEATURES

    grouped: dict[str, float] = {}
    for name, imp in zip(transformed_names, importances):
        base = name
        for c in CATEGORICAL_FEATURES:
            if name.startswith(f"{c}_"):
                base = c
                break
        grouped[base] = grouped.get(base, 0.0) + float(imp)

    ranked = sorted(grouped.items(), key=lambda x: x[1], reverse=True)
    return [
        {
            "feature": feat,
            "importance": round(val, 4),
            "note": "Global impurity-based RF importance; not a guaranteed causal explanation for individual predictions.",
        }
        for feat, val in ranked
    ]


def train_and_persist_model(db: Session, force_retrain: bool = False) -> dict:
    """Train RandomForestRegressor on chronological splits, evaluate on held-out test, persist via joblib."""
    model_file = Path(settings.model_path)
    if not force_retrain and model_file.exists():
        active_meta = db.query(ModelMetadata).filter(ModelMetadata.is_active.is_(True)).order_by(ModelMetadata.id.desc()).first()
        if active_meta:
            return {
                "status": "loaded_existing",
                "model_version": active_meta.model_version,
                "test_r2": active_meta.test_r2,
            }

    df = _build_training_dataframe(db)
    if len(df) < 100:
        raise RuntimeError(f"Insufficient historical promotion rows ({len(df)}) to train Random Forest model.")

    n = len(df)
    train_end = int(n * 0.70)
    val_end = int(n * 0.85)

    train_df = df.iloc[:train_end]
    val_df = df.iloc[train_end:val_end]
    test_df = df.iloc[val_end:]

    X_train, y_train = train_df[ALL_FEATURES], train_df["target_7d_units"].values
    X_val, y_val = val_df[ALL_FEATURES], val_df["target_7d_units"].values
    X_test, y_test = test_df[ALL_FEATURES], test_df["target_7d_units"].values

    # Select best max_depth / min_samples_leaf using chronological validation split
    candidates = [
        {"n_estimators": 140, "max_depth": 12, "min_samples_leaf": 3},
        {"n_estimators": 160, "max_depth": 16, "min_samples_leaf": 2},
        {"n_estimators": 180, "max_depth": None, "min_samples_leaf": 2},
    ]

    best_pipeline = None
    best_val_rmse = float("inf")
    best_params = candidates[0]

    for params in candidates:
        pre = ColumnTransformer(
            transformers=[
                ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL_FEATURES),
                ("num", "passthrough", NUMERIC_FEATURES),
            ]
        )
        pipe = Pipeline(
            steps=[
                ("preprocessor", pre),
                (
                    "regressor",
                    RandomForestRegressor(
                        n_estimators=params["n_estimators"],
                        max_depth=params["max_depth"],
                        min_samples_leaf=params["min_samples_leaf"],
                        random_state=settings.random_seed,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        pipe.fit(X_train, y_train)
        val_pred = pipe.predict(X_val)
        val_rmse = float(np.sqrt(mean_squared_error(y_val, val_pred)))
        if val_rmse < best_val_rmse:
            best_val_rmse = val_rmse
            best_pipeline = pipe
            best_params = params

    assert best_pipeline is not None

    # Compute validation downward residuals (pred - actual) for empirical conservative demand bound
    val_pred_best = best_pipeline.predict(X_val)
    over_errors = np.maximum(0.0, val_pred_best - y_val)
    val_res_p80 = float(np.quantile(over_errors, 0.80))
    val_res_p90 = float(np.quantile(over_errors, 0.90))

    # Evaluate once on strictly held-out chronological test set
    test_pred = best_pipeline.predict(X_test)
    test_mae = float(mean_absolute_error(y_test, test_pred))
    test_rmse = float(np.sqrt(mean_squared_error(y_test, test_pred)))
    test_r2 = float(r2_score(y_test, test_pred))

    # Simple historical-demand baseline on exact same test set
    baseline_pred = (
        test_df["prev_7d_units"].values
        * test_df["regional_demand_index"].values
        * test_df["seasonal_multiplier"].values
    )
    baseline_mae = float(mean_absolute_error(y_test, baseline_pred))
    baseline_rmse = float(np.sqrt(mean_squared_error(y_test, baseline_pred)))
    baseline_r2 = float(r2_score(y_test, baseline_pred))

    feat_importances = _aggregate_feature_importances(best_pipeline)
    trained_at = datetime.now(timezone.utc)
    version = f"rf-7d-{trained_at.strftime('%Y%m%d%H%M%S')}"

    artifact = {
        "pipeline": best_pipeline,
        "model_version": version,
        "best_params": best_params,
        "val_residual_p80": round(val_res_p80, 3),
        "val_residual_p90": round(val_res_p90, 3),
        "feature_importances": feat_importances,
        "trained_at": trained_at.isoformat(),
    }
    model_file.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, model_file)

    # Mark previous metadata inactive and insert new row
    db.query(ModelMetadata).update({ModelMetadata.is_active: False})
    meta = ModelMetadata(
        model_name="RandomForest7DayDemandForecaster",
        model_version=version,
        algorithm=f"RandomForestRegressor(n_estimators={best_params['n_estimators']}, max_depth={best_params['max_depth']}, min_samples_leaf={best_params['min_samples_leaf']})",
        horizon_days=settings.campaign_horizon_days,
        train_records=len(train_df),
        val_records=len(val_df),
        test_records=len(test_df),
        test_mae=round(test_mae, 3),
        test_rmse=round(test_rmse, 3),
        test_r2=round(test_r2, 4),
        baseline_mae=round(baseline_mae, 3),
        baseline_rmse=round(baseline_rmse, 3),
        baseline_r2=round(baseline_r2, 4),
        val_residual_p80=round(val_res_p80, 3),
        val_residual_p90=round(val_res_p90, 3),
        feature_importance_json=json.dumps(feat_importances),
        trained_at=trained_at,
        is_active=True,
    )
    db.add(meta)
    db.commit()

    return {
        "status": "trained",
        "model_version": version,
        "train_records": len(train_df),
        "val_records": len(val_df),
        "test_records": len(test_df),
        "test_mae": round(test_mae, 3),
        "test_rmse": round(test_rmse, 3),
        "test_r2": round(test_r2, 4),
        "baseline_mae": round(baseline_mae, 3),
        "baseline_rmse": round(baseline_rmse, 3),
        "baseline_r2": round(baseline_r2, 4),
    }
