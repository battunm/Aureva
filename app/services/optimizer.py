"""Constraint-based Promotion Optimization Engine & Explainability Generator."""

from datetime import date, datetime, timedelta, timezone
import json
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.ml.predictor import predict_campaign_demand_batch
from app.models import (
    CustomerSegment,
    DemandSignal,
    HistoricalPromotion,
    Inventory,
    Product,
    ProductAffinity,
    PromotionRecommendation,
    Region,
    Transaction,
)
from app.services.guardrails import (
    check_overlapping_campaigns,
    evaluate_business_guardrails,
)


CANDIDATE_DISCOUNTS = [0.0, 5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0, 40.0, 45.0, 50.0]

SEASON_MULTIPLIERS = {
    "Diwali": 1.48,
    "Sankranti": 1.28,
    "Christmas": 1.25,
    "Summer Sale": 1.22,
    "Festive Shopping": 1.32,
    "Regular": 1.00,
}


def _derive_pre_campaign_signals(
    db: Session,
    product: Product,
    region: Region,
    segment: CustomerSegment,
    season_name: str,
) -> dict:
    """Gather strictly pre-campaign historical features from DB."""
    # Latest transaction date in DB as reference anchor
    max_tx_date = db.query(func.max(Transaction.tx_date)).scalar() or date(2026, 12, 14)
    d7_start = max_tx_date - timedelta(days=6)
    d28_start = max_tx_date - timedelta(days=27)

    # Historical transactions for this product + region
    tx_7d = (
        db.query(func.coalesce(func.sum(Transaction.quantity), 0))
        .filter(
            Transaction.product_id == product.id,
            Transaction.region_id == region.id,
            Transaction.tx_date >= d7_start,
            Transaction.tx_date <= max_tx_date,
        )
        .scalar()
        or 0
    )
    tx_28d = (
        db.query(func.coalesce(func.sum(Transaction.quantity), 0))
        .filter(
            Transaction.product_id == product.id,
            Transaction.region_id == region.id,
            Transaction.tx_date >= d28_start,
            Transaction.tx_date <= max_tx_date,
        )
        .scalar()
        or 0
    )

    # Combine with historical promotions baselines if transaction count is sparse for a specific SKU-city
    hp_rows = (
        db.query(
            func.avg(HistoricalPromotion.prev_7d_units),
            func.avg(HistoricalPromotion.prev_28d_avg_7d_units),
            func.avg(HistoricalPromotion.hist_campaign_avg_lift),
        )
        .filter(
            HistoricalPromotion.product_id == product.id,
            HistoricalPromotion.region_id == region.id,
        )
        .first()
    )
    hp_prev7 = float(hp_rows[0]) if hp_rows and hp_rows[0] is not None else 12.0
    hp_prev28 = float(hp_rows[1]) if hp_rows and hp_rows[1] is not None else 12.0
    hist_lift = float(hp_rows[2]) if hp_rows and hp_rows[2] is not None else (1.1 + segment.discount_sensitivity * 0.4)

    prev_7d_units = round(max(float(tx_7d), hp_prev7), 2)
    prev_28d_avg_7d_units = round(max(float(tx_28d) / 4.0, hp_prev28), 2)

    ds = (
        db.query(DemandSignal)
        .filter(DemandSignal.region_id == region.id, DemandSignal.category == product.category)
        .first()
    )
    reg_demand_idx = float(ds.demand_index) if ds else float(region.base_demand_index)
    seas_mult = SEASON_MULTIPLIERS.get(season_name, float(ds.seasonal_multiplier) if ds else 1.0)

    aff = (
        db.query(ProductAffinity)
        .filter(ProductAffinity.segment_id == segment.id, ProductAffinity.product_id == product.id)
        .first()
    )
    affinity_score = float(aff.affinity_score) if aff else 0.45

    return {
        "prev_7d_units": prev_7d_units,
        "prev_28d_avg_7d_units": prev_28d_avg_7d_units,
        "regional_demand_index": round(reg_demand_idx, 3),
        "seasonal_multiplier": round(seas_mult, 3),
        "affinity_score": round(affinity_score, 3),
        "hist_campaign_avg_lift": round(hist_lift, 3),
        "co_purchase_sku": aff.co_purchase_sku if aff else None,
        "demand_note": ds.trend_note if ds else f"{region.city_name} baseline demand",
    }


def evaluate_promotion_candidates(
    db: Session,
    *,
    product_id: int,
    region_id: int,
    segment_id: int,
    season_name: str = "Festive Shopping",
    marketing_cost: float = 2500.0,
    start_date: date | None = None,
    allow_clearance: bool = False,
    persist_recommendation: bool = True,
) -> dict:
    """Evaluate 0%..50% discounts with ML demand forecasting + inventory budget + business guardrails."""
    product = db.query(Product).filter(Product.id == product_id).first()
    region = db.query(Region).filter(Region.id == region_id).first()
    segment = db.query(CustomerSegment).filter(CustomerSegment.id == segment_id).first()
    if not product or not region or not segment:
        raise ValueError("Invalid product_id, region_id, or segment_id.")

    inv = (
        db.query(Inventory)
        .filter(Inventory.product_id == product.id, Inventory.region_id == region.id)
        .first()
    )
    if not inv:
        raise ValueError("Inventory record not found for product and region.")

    eff_start = start_date or date(2026, 12, 15)
    eff_end = eff_start + timedelta(days=settings.campaign_horizon_days - 1)
    overlapping = check_overlapping_campaigns(db, product.id, region.id, eff_start, eff_end)

    signals = _derive_pre_campaign_signals(db, product, region, segment, season_name)

    # Calculate non-overlapping sellable inventory budget
    # Segment share of total customers determines portion already counted in target segment
    total_cust = max(1, db.query(func.sum(CustomerSegment.customer_count)).scalar() or 5000)
    target_share = min(0.6, max(0.08, segment.customer_count / total_cust))
    expected_non_target_7d_demand = int(
        round(inv.avg_daily_non_promo_demand * settings.campaign_horizon_days * (1.0 - target_share))
    )
    sellable_budget = max(
        0,
        inv.physical_stock - inv.reserved_stock - inv.safety_stock - expected_non_target_7d_demand,
    )

    base_margin_pct = (
        ((product.selling_price - product.unit_cost) / product.selling_price) * 100.0
        if product.selling_price > 0
        else 0.0
    )

    feature_rows = []
    for disc in CANDIDATE_DISCOUNTS:
        feature_rows.append(
            {
                "category": product.category,
                "segment_code": segment.code,
                "region_code": region.code,
                "season_name": season_name,
                "selling_price": float(product.selling_price),
                "unit_cost": float(product.unit_cost),
                "base_margin_pct": round(float(base_margin_pct), 3),
                "discount_pct": float(disc),
                "prev_7d_units": signals["prev_7d_units"],
                "prev_28d_avg_7d_units": signals["prev_28d_avg_7d_units"],
                "regional_demand_index": signals["regional_demand_index"],
                "seasonal_multiplier": signals["seasonal_multiplier"],
                "affinity_score": signals["affinity_score"],
                "hist_campaign_avg_lift": signals["hist_campaign_avg_lift"],
                "segment_discount_sensitivity": float(segment.discount_sensitivity),
            }
        )

    forecasts = predict_campaign_demand_batch(feature_rows, db=db)

    # Candidate 0% establishes No-Promotion Baseline Contribution
    f0 = forecasts[0]
    exp_fulfilled_0 = min(f0.expected_units, float(sellable_budget))
    cons_fulfilled_0 = min(f0.conservative_units, float(sellable_budget))
    baseline_contribution = (product.selling_price - product.unit_cost) * exp_fulfilled_0
    cons_baseline_contribution = (product.selling_price - product.unit_cost) * cons_fulfilled_0

    evaluated_candidates: list[dict] = []
    feasible_promo_candidates: list[dict] = []

    for disc, fc in zip(CANDIDATE_DISCOUNTS, forecasts):
        disc_rate = disc / 100.0
        discounted_price = round(product.selling_price * (1.0 - disc_rate), 2)
        gross_margin_pct = (
            round(((discounted_price - product.unit_cost) / discounted_price) * 100.0, 2)
            if discounted_price > 0
            else -100.0
        )

        exp_fulfilled = round(min(fc.expected_units, float(sellable_budget)), 2)
        cons_fulfilled = round(min(fc.conservative_units, float(sellable_budget)), 2)

        revenue = round(discounted_price * exp_fulfilled, 2)
        cogs = round(product.unit_cost * exp_fulfilled, 2)
        eff_mkt_cost = float(marketing_cost) if disc > 0 else 0.0
        contribution = round(revenue - cogs - eff_mkt_cost, 2)
        incremental_profit = round(contribution - baseline_contribution, 2)

        cons_revenue = round(discounted_price * cons_fulfilled, 2)
        cons_cogs = round(product.unit_cost * cons_fulfilled, 2)
        cons_contribution = round(cons_revenue - cons_cogs - eff_mkt_cost, 2)
        cons_incremental_profit = round(cons_contribution - cons_baseline_contribution, 2)

        guardrail = evaluate_business_guardrails(
            product=product,
            segment_code=segment.code,
            stock_status=inv.stock_status,
            discount_pct=disc,
            discounted_price=discounted_price,
            gross_margin_pct=gross_margin_pct,
            expected_demand_units=fc.expected_units,
            conservative_demand_units=fc.conservative_units,
            sellable_budget=sellable_budget,
            expected_fulfilled_units=exp_fulfilled,
            incremental_profit=incremental_profit,
            conservative_incremental_profit=cons_incremental_profit,
            overlapping_campaigns=overlapping,
            allow_clearance=allow_clearance,
        )

        cand_dict = {
            "discount_pct": disc,
            "discounted_price": discounted_price,
            "gross_margin_pct": gross_margin_pct,
            "expected_demand_units": fc.expected_units,
            "conservative_demand_units": fc.conservative_units,
            "expected_fulfilled_units": exp_fulfilled,
            "conservative_fulfilled_units": cons_fulfilled,
            "revenue": revenue,
            "cogs": cogs,
            "marketing_cost": eff_mkt_cost,
            "campaign_contribution": contribution,
            "baseline_contribution": round(baseline_contribution, 2),
            "incremental_profit": incremental_profit,
            "conservative_incremental_profit": cons_incremental_profit,
            "guardrail_passed": guardrail.passed,
            "risk_level": guardrail.risk_level,
            "violations": guardrail.violations,
            "warnings": guardrail.warnings,
        }
        evaluated_candidates.append(cand_dict)
        if disc > 0 and guardrail.passed and incremental_profit > 0:
            feasible_promo_candidates.append(cand_dict)

    # Select optimal feasible promotional candidate
    if feasible_promo_candidates:
        best = max(feasible_promo_candidates, key=lambda c: c["incremental_profit"])
        decision_status = "RECOMMENDED"
        rationale_summary = (
            f"Recommended {best['discount_pct']:.0f}% discount for {segment.name} in {region.city_name}: "
            f"forecasts {best['expected_demand_units']:.1f} units (conservative {best['conservative_demand_units']:.1f}) "
            f"within {sellable_budget} sellable units, generating +INR {best['incremental_profit']:,.2f} incremental profit "
            f"at {best['gross_margin_pct']:.1f}% gross margin."
        )
    else:
        best = evaluated_candidates[0]
        decision_status = "NO_PROMOTION_RECOMMENDED"
        top_reasons = set()
        for c in evaluated_candidates[1:]:
            if c["violations"]:
                top_reasons.add(c["violations"][0])
        reason_text = "; ".join(list(top_reasons)[:3]) or "No discount yielded positive incremental profit."
        rationale_summary = (
            f"NO PROMOTION RECOMMENDED for {product.name} ({region.city_name} / {segment.name}): {reason_text}"
        )

    # Operational risk flags
    risk_flags: list[str] = []
    if inv.stock_status == "LOW_STOCK":
        risk_flags.append(f"LOW_STOCK ({inv.physical_stock} physical vs {inv.reorder_point} reorder point)")
    if inv.stock_status == "EXCESS_STOCK":
        risk_flags.append(f"EXCESS_STOCK ({inv.physical_stock} physical / {inv.max_capacity} capacity — clearance priority)")
    if overlapping:
        risk_flags.append(f"CAMPAIGN_OVERLAP ({', '.join(c.campaign_code for c in overlapping)})")
    if base_margin_pct < product.min_margin_pct + 4:
        risk_flags.append(f"TIGHT_BASE_MARGIN ({base_margin_pct:.1f}% vs floor {product.min_margin_pct:.1f}%)")
    if not risk_flags:
        risk_flags.append("LOW_OPERATIONAL_RISK")

    explanation_payload = {
        "decision_status": decision_status,
        "forecast_nature": "Synthetic ML forecast (RandomForestRegressor) + empirical validation residual bound; not realized outcome.",
        "model_version": forecasts[0].model_version,
        "inventory_budget_breakdown": {
            "physical_stock": inv.physical_stock,
            "reserved_stock": inv.reserved_stock,
            "safety_stock": inv.safety_stock,
            "expected_non_target_7d_demand": expected_non_target_7d_demand,
            "sellable_inventory_budget": sellable_budget,
            "stock_status": inv.stock_status,
            "inventory_version": inv.version,
        },
        "demand_drivers": {
            "prev_7d_units": signals["prev_7d_units"],
            "prev_28d_avg_7d_units": signals["prev_28d_avg_7d_units"],
            "regional_demand_index": signals["regional_demand_index"],
            "seasonal_multiplier": signals["seasonal_multiplier"],
            "affinity_score": signals["affinity_score"],
            "segment_discount_sensitivity": segment.discount_sensitivity,
            "hist_campaign_avg_lift": signals["hist_campaign_avg_lift"],
            "co_purchase_sku": signals["co_purchase_sku"],
            "demand_note": signals["demand_note"],
        },
        "baseline_0pct": evaluated_candidates[0],
        "selected_offer": best,
        "risk_flags": risk_flags,
    }

    if persist_recommendation:
        rec = (
            db.query(PromotionRecommendation)
            .filter(
                PromotionRecommendation.product_id == product.id,
                PromotionRecommendation.region_id == region.id,
                PromotionRecommendation.segment_id == segment.id,
            )
            .first()
        )
        now_utc = datetime.now(timezone.utc)
        if not rec:
            rec = PromotionRecommendation(
                product_id=product.id,
                region_id=region.id,
                segment_id=segment.id,
            )
            db.add(rec)

        rec.season_name = season_name
        rec.decision_status = decision_status
        rec.recommended_discount_pct = best["discount_pct"] if decision_status == "RECOMMENDED" else 0.0
        rec.expected_demand_units = best["expected_demand_units"]
        rec.conservative_demand_units = best["conservative_demand_units"]
        rec.sellable_inventory_budget = sellable_budget
        rec.expected_fulfilled_units = best["expected_fulfilled_units"]
        rec.expected_revenue = best["revenue"]
        rec.expected_incremental_profit = best["incremental_profit"] if decision_status == "RECOMMENDED" else 0.0
        rec.gross_margin_pct = best["gross_margin_pct"]
        rec.risk_level = best["risk_level"]
        rec.rationale_summary = rationale_summary
        rec.explanation_json = json.dumps(explanation_payload)
        rec.is_stale = False
        rec.computed_at = now_utc
        db.commit()

    return {
        "product": {
            "id": product.id,
            "sku": product.sku,
            "name": product.name,
            "category": product.category,
            "brand": product.brand,
            "selling_price": product.selling_price,
            "unit_cost": product.unit_cost,
            "base_margin_pct": round(base_margin_pct, 2),
            "min_margin_pct": product.min_margin_pct,
        },
        "region": {
            "id": region.id,
            "code": region.code,
            "city_name": region.city_name,
            "base_demand_index": region.base_demand_index,
        },
        "segment": {
            "id": segment.id,
            "code": segment.code,
            "name": segment.name,
            "discount_sensitivity": segment.discount_sensitivity,
        },
        "season_name": season_name,
        "planning_window": {"start_date": eff_start.isoformat(), "end_date": eff_end.isoformat(), "days": settings.campaign_horizon_days},
        "decision_status": decision_status,
        "recommended_discount_pct": best["discount_pct"] if decision_status == "RECOMMENDED" else 0.0,
        "rationale_summary": rationale_summary,
        "explanation": explanation_payload,
        "candidates": evaluated_candidates,
    }


def seed_initial_recommendations(db: Session) -> int:
    """Pre-compute a curated representative batch of recommendations across low/healthy/excess inventory."""
    if db.query(PromotionRecommendation).count() > 0:
        return 0

    segments = db.query(CustomerSegment).all()
    invs = db.query(Inventory).limit(18).all()
    count = 0
    for idx, inv in enumerate(invs):
        seg = segments[idx % len(segments)]
        evaluate_promotion_candidates(
            db,
            product_id=inv.product_id,
            region_id=inv.region_id,
            segment_id=seg.id,
            season_name="Festive Shopping",
            persist_recommendation=True,
        )
        count += 1
    return count


def recalculate_recommendations_for_scope(
    db: Session,
    *,
    product_id: int | None = None,
    region_id: int | None = None,
    category: str | None = None,
) -> int:
    """Dynamically recalculate stored PromotionRecommendations affected by inventory or demand changes."""
    q = db.query(PromotionRecommendation).join(Product, PromotionRecommendation.product_id == Product.id)
    if product_id is not None:
        q = q.filter(PromotionRecommendation.product_id == product_id)
    if region_id is not None:
        q = q.filter(PromotionRecommendation.region_id == region_id)
    if category is not None:
        q = q.filter(Product.category == category)

    recs = q.all()
    updated = 0
    for rec in recs:
        evaluate_promotion_candidates(
            db,
            product_id=rec.product_id,
            region_id=rec.region_id,
            segment_id=rec.segment_id,
            season_name=rec.season_name,
            persist_recommendation=True,
        )
        updated += 1
    return updated
