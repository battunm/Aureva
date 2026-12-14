"""Relational database models for Aureva (20 core entities)."""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(160), unique=True, nullable=True, index=True)
    full_name = Column(String(120), nullable=False)
    role = Column(String(40), nullable=False, index=True)
    # Roles: admin, marketing_manager, inventory_manager, campaign_approver, business_analyst
    requested_role = Column(String(40), nullable=True)
    password_hash = Column(String(256), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    failed_login_attempts = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    sessions = relationship("SessionToken", back_populates="user", cascade="all, delete-orphan")


class SessionToken(Base):
    __tablename__ = "sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked = Column(Boolean, default=False, nullable=False)
    ip_address = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="sessions")


class Region(Base):
    __tablename__ = "regions"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(16), unique=True, nullable=False, index=True)
    city_name = Column(String(80), unique=True, nullable=False)
    state = Column(String(80), nullable=False)
    zone = Column(String(40), nullable=False)
    store_count = Column(Integer, nullable=False, default=1)
    base_demand_index = Column(Float, nullable=False, default=1.0)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class CustomerSegment(Base):
    __tablename__ = "customer_segments"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(80), unique=True, nullable=False)
    description = Column(Text, nullable=False)
    recommended_strategy = Column(Text, nullable=False)
    customer_count = Column(Integer, nullable=False, default=0)
    avg_recency_days = Column(Float, nullable=False, default=0.0)
    avg_frequency = Column(Float, nullable=False, default=0.0)
    avg_monetary = Column(Float, nullable=False, default=0.0)
    avg_order_value = Column(Float, nullable=False, default=0.0)
    discount_sensitivity = Column(Float, nullable=False, default=0.5)
    preferred_categories_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Customer(Base):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True, index=True)
    customer_code = Column(String(32), unique=True, nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="RESTRICT"), nullable=False, index=True)
    segment_id = Column(Integer, ForeignKey("customer_segments.id", ondelete="SET NULL"), nullable=True, index=True)
    recency_days = Column(Integer, nullable=False, default=30)
    frequency = Column(Integer, nullable=False, default=1)
    monetary_value = Column(Float, nullable=False, default=0.0)
    avg_order_value = Column(Float, nullable=False, default=0.0)
    discount_sensitivity = Column(Float, nullable=False, default=0.5)
    preferred_category = Column(String(64), nullable=False, default="Grocery")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    region = relationship("Region")
    segment = relationship("CustomerSegment")


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    sku = Column(String(32), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    category = Column(String(64), nullable=False, index=True)
    brand = Column(String(80), nullable=False)
    selling_price = Column(Float, nullable=False)
    unit_cost = Column(Float, nullable=False)
    min_margin_pct = Column(Float, nullable=False, default=12.0)
    is_perishable = Column(Boolean, default=False, nullable=False)
    lead_time_days = Column(Integer, nullable=False, default=7)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class Inventory(Base):
    __tablename__ = "inventory"
    __table_args__ = (
        UniqueConstraint("product_id", "region_id", name="uq_inventory_product_region"),
        Index("ix_inventory_stock_status", "stock_status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="CASCADE"), nullable=False, index=True)
    physical_stock = Column(Integer, nullable=False, default=0)
    reserved_stock = Column(Integer, nullable=False, default=0)
    safety_stock = Column(Integer, nullable=False, default=15)
    reorder_point = Column(Integer, nullable=False, default=30)
    max_capacity = Column(Integer, nullable=False, default=500)
    avg_daily_non_promo_demand = Column(Float, nullable=False, default=3.0)
    stock_status = Column(String(24), nullable=False, default="HEALTHY")  # LOW_STOCK, HEALTHY, EXCESS_STOCK
    version = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    product = relationship("Product")
    region = relationship("Region")


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_tx_date_prod_reg", "tx_date", "product_id", "region_id"),
        Index("ix_tx_cust_date", "customer_id", "tx_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    tx_code = Column(String(40), unique=True, nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="CASCADE"), nullable=False, index=True)
    tx_date = Column(Date, nullable=False, index=True)
    quantity = Column(Integer, nullable=False)
    unit_price = Column(Float, nullable=False)
    discount_pct = Column(Float, nullable=False, default=0.0)
    revenue = Column(Float, nullable=False)
    season_name = Column(String(40), nullable=False, default="Regular")
    was_promoted = Column(Boolean, default=False, nullable=False)


class HistoricalPromotion(Base):
    __tablename__ = "historical_promotions"
    __table_args__ = (
        Index("ix_hist_promo_lookup", "product_id", "region_id", "segment_id", "start_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    promo_code = Column(String(40), unique=True, nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="CASCADE"), nullable=False, index=True)
    segment_id = Column(Integer, ForeignKey("customer_segments.id", ondelete="CASCADE"), nullable=False, index=True)
    start_date = Column(Date, nullable=False, index=True)
    end_date = Column(Date, nullable=False)
    season_name = Column(String(40), nullable=False)
    discount_pct = Column(Float, nullable=False)
    prev_7d_units = Column(Float, nullable=False)
    prev_28d_avg_7d_units = Column(Float, nullable=False)
    regional_demand_index = Column(Float, nullable=False)
    seasonal_multiplier = Column(Float, nullable=False)
    affinity_score = Column(Float, nullable=False)
    hist_campaign_avg_lift = Column(Float, nullable=False)
    realized_7d_units = Column(Float, nullable=False)
    realized_revenue = Column(Float, nullable=False)
    realized_profit = Column(Float, nullable=False)


class DemandSignal(Base):
    __tablename__ = "demand_signals"
    __table_args__ = (
        UniqueConstraint("region_id", "category", name="uq_demand_signal_region_category"),
    )

    id = Column(Integer, primary_key=True, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="CASCADE"), nullable=False, index=True)
    category = Column(String(64), nullable=False, index=True)
    season_name = Column(String(40), nullable=False, default="Festive Shopping")
    demand_index = Column(Float, nullable=False, default=1.0)
    seasonal_multiplier = Column(Float, nullable=False, default=1.0)
    trend_note = Column(String(240), nullable=False, default="Baseline regional demand")
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    region = relationship("Region")


class ProductAffinity(Base):
    __tablename__ = "product_affinity"
    __table_args__ = (
        UniqueConstraint("segment_id", "product_id", name="uq_affinity_segment_product"),
    )

    id = Column(Integer, primary_key=True, index=True)
    segment_id = Column(Integer, ForeignKey("customer_segments.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    affinity_score = Column(Float, nullable=False, default=0.5)
    purchase_share = Column(Float, nullable=False, default=0.0)
    avg_discount_taken = Column(Float, nullable=False, default=0.0)
    co_purchase_sku = Column(String(32), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    segment = relationship("CustomerSegment")
    product = relationship("Product")


class PromotionRecommendation(Base):
    __tablename__ = "promotion_recommendations"
    __table_args__ = (
        UniqueConstraint("product_id", "region_id", "segment_id", name="uq_rec_prod_reg_seg"),
    )

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="CASCADE"), nullable=False, index=True)
    segment_id = Column(Integer, ForeignKey("customer_segments.id", ondelete="CASCADE"), nullable=False, index=True)
    season_name = Column(String(40), nullable=False, default="Festive Shopping")
    decision_status = Column(String(32), nullable=False)  # RECOMMENDED, NO_PROMOTION_RECOMMENDED
    recommended_discount_pct = Column(Float, nullable=False, default=0.0)
    expected_demand_units = Column(Float, nullable=False, default=0.0)
    conservative_demand_units = Column(Float, nullable=False, default=0.0)
    sellable_inventory_budget = Column(Integer, nullable=False, default=0)
    expected_fulfilled_units = Column(Float, nullable=False, default=0.0)
    expected_revenue = Column(Float, nullable=False, default=0.0)
    expected_incremental_profit = Column(Float, nullable=False, default=0.0)
    gross_margin_pct = Column(Float, nullable=False, default=0.0)
    risk_level = Column(String(24), nullable=False, default="LOW")
    rationale_summary = Column(Text, nullable=False)
    explanation_json = Column(Text, nullable=False)
    is_stale = Column(Boolean, default=False, nullable=False)
    computed_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    product = relationship("Product")
    region = relationship("Region")
    segment = relationship("CustomerSegment")


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        Index("ix_campaign_overlap", "product_id", "region_id", "status", "start_date", "end_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    campaign_code = Column(String(40), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False, index=True)
    region_id = Column(Integer, ForeignKey("regions.id", ondelete="RESTRICT"), nullable=False, index=True)
    segment_id = Column(Integer, ForeignKey("customer_segments.id", ondelete="RESTRICT"), nullable=False, index=True)
    season_name = Column(String(40), nullable=False)
    discount_pct = Column(Float, nullable=False)
    marketing_cost = Column(Float, nullable=False, default=2500.0)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    status = Column(String(32), nullable=False, default="PENDING_APPROVAL", index=True)
    # Statuses: PENDING_APPROVAL, APPROVED, REJECTED, CANCELLED
    forecast_expected_units = Column(Float, nullable=False)
    forecast_conservative_units = Column(Float, nullable=False)
    reserved_units = Column(Integer, nullable=False, default=0)
    forecast_revenue = Column(Float, nullable=False)
    forecast_incremental_profit = Column(Float, nullable=False)
    gross_margin_pct = Column(Float, nullable=False)
    is_synthetic_forecast = Column(Boolean, default=True, nullable=False)
    realized_units = Column(Float, nullable=True)  # Null until actual campaign outcomes are recorded
    guardrail_summary = Column(Text, nullable=False)
    created_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    product = relationship("Product")
    region = relationship("Region")
    segment = relationship("CustomerSegment")
    created_by = relationship("User")


class CampaignReservation(Base):
    __tablename__ = "campaign_reservations"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    inventory_id = Column(Integer, ForeignKey("inventory.id", ondelete="CASCADE"), nullable=False, index=True)
    reserved_units = Column(Integer, nullable=False)
    status = Column(String(24), nullable=False, default="ACTIVE")  # ACTIVE, RELEASED
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    released_at = Column(DateTime(timezone=True), nullable=True)

    campaign = relationship("Campaign")
    inventory = relationship("Inventory")


class CampaignDecision(Base):
    __tablename__ = "campaign_decisions"

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    decided_by_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    decision = Column(String(32), nullable=False)  # SUBMITTED, APPROVED, REJECTED, CANCELLED
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaign = relationship("Campaign")
    decided_by = relationship("User")


class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"

    id = Column(Integer, primary_key=True, index=True)
    doc_key = Column(String(64), unique=True, nullable=False, index=True)
    title = Column(String(160), nullable=False)
    category = Column(String(64), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_strategy = Column(String(32), nullable=False)  # section, sliding_overlap
    section_heading = Column(String(160), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    text = Column(Text, nullable=False)
    token_count = Column(Integer, nullable=False)

    document = relationship("KnowledgeDocument")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    actor_username = Column(String(64), nullable=False, index=True)
    actor_role = Column(String(40), nullable=False)
    action = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(64), nullable=False)
    entity_id = Column(String(64), nullable=False)
    severity = Column(String(24), nullable=False, default="INFO")  # INFO, WARNING, SECURITY_BLOCK
    details_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class LiveUpdateEvent(Base):
    __tablename__ = "live_update_events"

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    summary = Column(String(240), nullable=False)
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class ModelMetadata(Base):
    __tablename__ = "model_metadata"

    id = Column(Integer, primary_key=True, index=True)
    model_name = Column(String(80), nullable=False)
    model_version = Column(String(40), nullable=False)
    algorithm = Column(String(80), nullable=False)
    horizon_days = Column(Integer, nullable=False, default=7)
    train_records = Column(Integer, nullable=False)
    val_records = Column(Integer, nullable=False)
    test_records = Column(Integer, nullable=False)
    test_mae = Column(Float, nullable=False)
    test_rmse = Column(Float, nullable=False)
    test_r2 = Column(Float, nullable=False)
    baseline_mae = Column(Float, nullable=False)
    baseline_rmse = Column(Float, nullable=False)
    baseline_r2 = Column(Float, nullable=False)
    val_residual_p80 = Column(Float, nullable=False)
    val_residual_p90 = Column(Float, nullable=False)
    feature_importance_json = Column(Text, nullable=False)
    trained_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
