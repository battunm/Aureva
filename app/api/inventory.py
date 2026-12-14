"""Inventory, products, regions, and regional demand signal endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product, Region, User
from app.schemas import DemandSignalUpdateRequest, InventoryUpdateRequest
from app.security import get_current_user, require_roles
from app.services.inventory import (
    list_demand_signals,
    list_inventory,
    update_demand_signal,
    update_inventory_stock,
)


router = APIRouter(prefix="/api", tags=["Inventory & Catalog"])


@router.get("/products")
def list_products(
    category: str | None = Query(default=None),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Product).order_by(Product.category.asc(), Product.sku.asc())
    if category:
        q = q.filter(Product.category == category)
    return [
        {
            "id": p.id,
            "sku": p.sku,
            "name": p.name,
            "category": p.category,
            "brand": p.brand,
            "selling_price": p.selling_price,
            "unit_cost": p.unit_cost,
            "min_margin_pct": p.min_margin_pct,
            "is_perishable": p.is_perishable,
            "lead_time_days": p.lead_time_days,
        }
        for p in q.all()
    ]


@router.get("/regions")
def list_regions(
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return [
        {
            "id": r.id,
            "code": r.code,
            "city_name": r.city_name,
            "state": r.state,
            "zone": r.zone,
            "store_count": r.store_count,
            "base_demand_index": r.base_demand_index,
        }
        for r in db.query(Region).order_by(Region.city_name.asc()).all()
    ]


@router.get("/inventory")
def get_inventory(
    region_id: int | None = Query(default=None),
    category: str | None = Query(default=None),
    stock_status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=120, ge=1, le=500),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_inventory(
        db,
        region_id=region_id,
        category=category,
        stock_status=stock_status,
        search=search,
        limit=limit,
    )


@router.patch("/inventory/{inventory_id}")
def patch_inventory(
    inventory_id: int,
    payload: InventoryUpdateRequest,
    user: User = Depends(require_roles("inventory_manager", "admin")),
    db: Session = Depends(get_db),
):
    return update_inventory_stock(db, inventory_id, payload, user)


@router.get("/demand-signals")
def get_demand_signals(
    region_id: int | None = Query(default=None),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return list_demand_signals(db, region_id=region_id)


@router.put("/demand-signals")
def put_demand_signal(
    payload: DemandSignalUpdateRequest,
    user: User = Depends(require_roles("inventory_manager", "marketing_manager", "admin")),
    db: Session = Depends(get_db),
):
    return update_demand_signal(db, payload, user)
