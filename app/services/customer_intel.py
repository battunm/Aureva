"""Customer intelligence, RFM/K-Means segmentation analytics, and product affinity service."""

import json
import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Customer, CustomerSegment, Product, ProductAffinity, Region, Transaction


def get_segments_intelligence(db: Session) -> dict:
    """Return full database-derived customer segment profiles, regional distributions, and top affinities."""
    segments = db.query(CustomerSegment).order_by(CustomerSegment.id.asc()).all()
    total_customers = db.query(func.count(Customer.id)).scalar() or 1

    # Regional distribution per segment from real DB
    reg_dist_rows = (
        db.query(Customer.segment_id, Region.city_name, func.count(Customer.id))
        .join(Region, Customer.region_id == Region.id)
        .group_by(Customer.segment_id, Region.city_name)
        .all()
    )
    reg_dist_map: dict[int, list[dict]] = {}
    for seg_id, city_name, cnt in reg_dist_rows:
        reg_dist_map.setdefault(seg_id, []).append({"city": city_name, "count": int(cnt)})

    # Category spend share per segment from real transactions
    cat_spend_rows = (
        db.query(Customer.segment_id, Product.category, func.sum(Transaction.revenue))
        .join(Customer, Transaction.customer_id == Customer.id)
        .join(Product, Transaction.product_id == Product.id)
        .group_by(Customer.segment_id, Product.category)
        .all()
    )
    cat_spend_map: dict[int, list[dict]] = {}
    for seg_id, cat, rev in cat_spend_rows:
        cat_spend_map.setdefault(seg_id, []).append({"category": cat, "revenue": round(float(rev or 0.0), 2)})

    # Live K-Means RFM behavioral clustering diagnostic on all customers
    cust_features = db.query(
        Customer.recency_days,
        Customer.frequency,
        Customer.monetary_value,
        Customer.discount_sensitivity,
    ).all()
    kmeans_summary = {}
    if len(cust_features) >= 12:
        X = np.array(cust_features, dtype=float)
        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X)
        km = KMeans(n_clusters=min(6, len(segments)), random_state=settings.random_seed, n_init=10)
        labels = km.fit_predict(X_scaled)
        counts = np.bincount(labels)
        kmeans_summary = {
            "algorithm": "KMeans(k=6, StandardScaler on Recency, Frequency, Monetary, DiscountSensitivity)",
            "customers_clustered": len(cust_features),
            "inertia": round(float(km.inertia_), 2),
            "cluster_sizes": [int(c) for c in counts],
        }

    result_segments = []
    for seg in segments:
        top_aff = (
            db.query(ProductAffinity, Product)
            .join(Product, ProductAffinity.product_id == Product.id)
            .filter(ProductAffinity.segment_id == seg.id)
            .order_by(ProductAffinity.affinity_score.desc())
            .limit(5)
            .all()
        )
        top_categories = sorted(cat_spend_map.get(seg.id, []), key=lambda x: x["revenue"], reverse=True)[:5]
        reg_dist = sorted(reg_dist_map.get(seg.id, []), key=lambda x: x["count"], reverse=True)
        share_pct = round((seg.customer_count / total_customers) * 100.0, 1)

        result_segments.append(
            {
                "id": seg.id,
                "code": seg.code,
                "name": seg.name,
                "description": seg.description,
                "recommended_strategy": seg.recommended_strategy,
                "customer_count": seg.customer_count,
                "share_pct": share_pct,
                "avg_recency_days": seg.avg_recency_days,
                "avg_frequency": seg.avg_frequency,
                "avg_monetary": seg.avg_monetary,
                "avg_order_value": seg.avg_order_value,
                "discount_sensitivity": seg.discount_sensitivity,
                "preferred_categories": json.loads(seg.preferred_categories_json),
                "top_spending_categories": top_categories,
                "regional_distribution": reg_dist,
                "top_product_affinities": [
                    {
                        "product_id": p.id,
                        "sku": p.sku,
                        "product_name": p.name,
                        "category": p.category,
                        "affinity_score": pa.affinity_score,
                        "purchase_share": pa.purchase_share,
                        "co_purchase_sku": pa.co_purchase_sku,
                    }
                    for pa, p in top_aff
                ],
            }
        )

    return {
        "total_customers": total_customers,
        "kmeans_diagnostics": kmeans_summary,
        "segments": result_segments,
    }


def get_product_affinity_matrix(db: Session, segment_id: int | None = None, category: str | None = None, limit: int = 30) -> list[dict]:
    """Query top segment-product affinities with optional filters."""
    q = (
        db.query(ProductAffinity, CustomerSegment, Product)
        .join(CustomerSegment, ProductAffinity.segment_id == CustomerSegment.id)
        .join(Product, ProductAffinity.product_id == Product.id)
    )
    if segment_id is not None:
        q = q.filter(ProductAffinity.segment_id == segment_id)
    if category:
        q = q.filter(Product.category == category)

    rows = q.order_by(ProductAffinity.affinity_score.desc()).limit(limit).all()
    return [
        {
            "segment_id": seg.id,
            "segment_name": seg.name,
            "segment_code": seg.code,
            "product_id": prod.id,
            "sku": prod.sku,
            "product_name": prod.name,
            "category": prod.category,
            "selling_price": prod.selling_price,
            "affinity_score": pa.affinity_score,
            "purchase_share": pa.purchase_share,
            "avg_discount_taken": pa.avg_discount_taken,
            "co_purchase_sku": pa.co_purchase_sku,
        }
        for pa, seg, prod in rows
    ]
