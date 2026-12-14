"""Tests for synthetic data reproducibility, idempotency, ML model evaluation, and customer intelligence."""

from app.models import Customer, Product, Region, Transaction, HistoricalPromotion
from app.seed_data import seed_database_if_empty
from tests.conftest import auth_headers


def test_synthetic_data_counts_and_idempotency(db_session):
    assert db_session.query(Customer).count() == 5000
    assert db_session.query(Product).count() == 144
    assert db_session.query(Region).count() == 6
    assert db_session.query(Transaction).count() == 30000
    assert db_session.query(HistoricalPromotion).count() == 2400

    # Re-running seed must be a no-op
    ran = seed_database_if_empty(db_session)
    assert ran is False
    assert db_session.query(Customer).count() == 5000


def test_ml_evaluation_beats_baseline(client):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    resp = client.get("/api/ml/metrics", headers=headers)
    assert resp.status_code == 200
    data = resp.json()

    splits = data["splits"]
    assert splits["train_records"] + splits["val_records"] + splits["test_records"] == 2400
    assert data["held_out_test_metrics"]["mae"] < data["historical_baseline_metrics"]["mae"]
    assert data["held_out_test_metrics"]["r2"] > data["historical_baseline_metrics"]["r2"]
    assert data["held_out_test_metrics"]["r2"] > 0.70
    assert "not a calibrated probability" in data["uncertainty_estimation"]["disclaimer"].lower()
    assert len(data["global_feature_importances"]) >= 10


def test_customer_segments_and_affinity(client):
    headers = auth_headers(client, "analyst", "Analyst@Promo2026")
    seg_resp = client.get("/api/customers/segments", headers=headers)
    assert seg_resp.status_code == 200
    seg_data = seg_resp.json()
    assert seg_data["total_customers"] == 5000
    assert len(seg_data["segments"]) == 6
    assert seg_data["kmeans_diagnostics"]["customers_clustered"] == 5000

    aff_resp = client.get("/api/customers/affinity?limit=15", headers=headers)
    assert aff_resp.status_code == 200
    assert len(aff_resp.json()) == 15
