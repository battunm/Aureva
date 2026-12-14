"""Inventory & regional demand signal service with optimistic locking and dynamic recalculation."""

import json
from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import (
    DemandSignal,
    Inventory,
    LiveUpdateEvent,
    Product,
    Region,
    User,
)
from app.schemas import DemandSignalUpdateRequest, InventoryUpdateRequest
from app.security import log_audit
from app.seed_data import _compute_stock_status
from app.services.optimizer import recalculate_recommendations_for_scope


def list_inventory(
    db: Session,
    region_id: int | None = None,
    category: str | None = None,
    stock_status: str | None = None,
    search: str | None = None,
    limit: int = 120,
) -> list[dict]:
    q = (
        db.query(Inventory, Product, Region)
        .join(Product, Inventory.product_id == Product.id)
        .join(Region, Inventory.region_id == Region.id)
    )
    if region_id is not None:
        q = q.filter(Inventory.region_id == region_id)
    if category:
        q = q.filter(Product.category == category)
    if stock_status:
        q = q.filter(Inventory.stock_status == stock_status)
    if search:
        like_pat = f"%{search.strip()}%"
        q = q.filter((Product.name.ilike(like_pat)) | (Product.sku.ilike(like_pat)))

    rows = q.order_by(Inventory.stock_status.asc(), Inventory.physical_stock.asc()).limit(limit).all()
    results = []
    for inv, prod, reg in rows:
        available = max(0, inv.physical_stock - inv.reserved_stock - inv.safety_stock)
        results.append(
            {
                "id": inv.id,
                "product_id": prod.id,
                "sku": prod.sku,
                "product_name": prod.name,
                "category": prod.category,
                "selling_price": prod.selling_price,
                "unit_cost": prod.unit_cost,
                "min_margin_pct": prod.min_margin_pct,
                "region_id": reg.id,
                "city_name": reg.city_name,
                "region_code": reg.code,
                "physical_stock": inv.physical_stock,
                "reserved_stock": inv.reserved_stock,
                "safety_stock": inv.safety_stock,
                "available_above_safety": available,
                "reorder_point": inv.reorder_point,
                "max_capacity": inv.max_capacity,
                "avg_daily_non_promo_demand": inv.avg_daily_non_promo_demand,
                "stock_status": inv.stock_status,
                "version": inv.version,
                "updated_at": inv.updated_at.isoformat(),
            }
        )
    return results


def update_inventory_stock(db: Session, inventory_id: int, payload: InventoryUpdateRequest, user: User) -> dict:
    """Update physical/safety stock using optimistic version locking and trigger recommendation recalculation."""
    inv = db.query(Inventory).filter(Inventory.id == inventory_id).first()
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inventory record not found.")

    if inv.version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Optimistic lock conflict: expected version {payload.expected_version}, current is {inv.version}. Refresh and retry.",
        )

    if payload.physical_stock < inv.reserved_stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Physical stock ({payload.physical_stock}) cannot be lower than reserved campaign stock ({inv.reserved_stock}).",
        )

    new_safety = payload.safety_stock if payload.safety_stock is not None else inv.safety_stock
    new_status = _compute_stock_status(payload.physical_stock, inv.reorder_point, inv.max_capacity)
    old_stock = inv.physical_stock
    old_status = inv.stock_status

    updated_rows = (
        db.query(Inventory)
        .filter(Inventory.id == inv.id, Inventory.version == payload.expected_version)
        .update(
            {
                Inventory.physical_stock: payload.physical_stock,
                Inventory.safety_stock: new_safety,
                Inventory.stock_status: new_status,
                Inventory.version: payload.expected_version + 1,
            },
            synchronize_session=False,
        )
    )
    if updated_rows == 0:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Concurrent update conflict on inventory row.")

    db.expire(inv)
    inv = db.query(Inventory).filter(Inventory.id == inventory_id).first()
    prod = db.query(Product).filter(Product.id == inv.product_id).first()
    reg = db.query(Region).filter(Region.id == inv.region_id).first()

    recalculated = recalculate_recommendations_for_scope(db, product_id=inv.product_id, region_id=inv.region_id)

    db.add(
        LiveUpdateEvent(
            event_type="INVENTORY_UPDATED",
            summary=(
                f"{prod.sku} in {reg.city_name}: stock {old_stock} -> {inv.physical_stock} "
                f"({old_status} -> {inv.stock_status}); {recalculated} recommendations recalculated."
            ),
            payload_json=json.dumps(
                {
                    "inventory_id": inv.id,
                    "product_id": inv.product_id,
                    "region_id": inv.region_id,
                    "old_stock": old_stock,
                    "new_stock": inv.physical_stock,
                    "recalculated_count": recalculated,
                }
            ),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="INVENTORY_UPDATED",
        entity_type="inventory",
        entity_id=inv.id,
        details={
            "sku": prod.sku,
            "city": reg.city_name,
            "old_stock": old_stock,
            "new_stock": inv.physical_stock,
            "note": payload.note,
            "recalculated": recalculated,
        },
        commit=False,
    )
    db.commit()

    return {
        "inventory_id": inv.id,
        "product_id": inv.product_id,
        "region_id": inv.region_id,
        "physical_stock": inv.physical_stock,
        "reserved_stock": inv.reserved_stock,
        "safety_stock": inv.safety_stock,
        "stock_status": inv.stock_status,
        "version": inv.version,
        "recalculated_recommendations": recalculated,
    }


def list_demand_signals(db: Session, region_id: int | None = None) -> list[dict]:
    q = db.query(DemandSignal, Region).join(Region, DemandSignal.region_id == Region.id)
    if region_id is not None:
        q = q.filter(DemandSignal.region_id == region_id)
    rows = q.order_by(Region.city_name.asc(), DemandSignal.category.asc()).all()
    return [
        {
            "id": ds.id,
            "region_id": reg.id,
            "city_name": reg.city_name,
            "category": ds.category,
            "season_name": ds.season_name,
            "demand_index": ds.demand_index,
            "seasonal_multiplier": ds.seasonal_multiplier,
            "trend_note": ds.trend_note,
            "updated_at": ds.updated_at.isoformat(),
        }
        for ds, reg in rows
    ]


def update_demand_signal(db: Session, payload: DemandSignalUpdateRequest, user: User) -> dict:
    """Update regional category demand index and trigger dynamic recommendation recalculation."""
    ds = (
        db.query(DemandSignal)
        .filter(DemandSignal.region_id == payload.region_id, DemandSignal.category == payload.category)
        .first()
    )
    if not ds:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Demand signal for region & category not found.")

    old_idx = ds.demand_index
    ds.demand_index = payload.demand_index
    ds.seasonal_multiplier = payload.seasonal_multiplier
    ds.season_name = payload.season_name
    ds.trend_note = payload.trend_note
    db.commit()

    reg = db.query(Region).filter(Region.id == payload.region_id).first()
    recalculated = recalculate_recommendations_for_scope(db, region_id=payload.region_id, category=payload.category)

    db.add(
        LiveUpdateEvent(
            event_type="DEMAND_SIGNAL_UPDATED",
            summary=(
                f"{reg.city_name} {payload.category} demand index {old_idx:.2f} -> {payload.demand_index:.2f} "
                f"({payload.season_name}); {recalculated} recommendations recalculated."
            ),
            payload_json=json.dumps(
                {
                    "region_id": payload.region_id,
                    "category": payload.category,
                    "old_demand_index": old_idx,
                    "new_demand_index": payload.demand_index,
                    "recalculated_count": recalculated,
                }
            ),
        )
    )
    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="DEMAND_SIGNAL_UPDATED",
        entity_type="demand_signal",
        entity_id=f"{reg.code}-{payload.category}",
        details={"old_index": old_idx, "new_index": payload.demand_index, "season": payload.season_name, "recalculated": recalculated},
    )

    return {
        "region_id": payload.region_id,
        "city_name": reg.city_name,
        "category": payload.category,
        "demand_index": ds.demand_index,
        "seasonal_multiplier": ds.seasonal_multiplier,
        "season_name": ds.season_name,
        "recalculated_recommendations": recalculated,
    }
