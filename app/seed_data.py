"""Reproducible synthetic Indian retail dataset generator (seed=42, idempotent)."""

from datetime import date, datetime, timedelta, timezone
import json
import numpy as np
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    AuditLog,
    Campaign,
    CampaignDecision,
    CampaignReservation,
    Customer,
    CustomerSegment,
    DemandSignal,
    HistoricalPromotion,
    Inventory,
    KnowledgeChunk,
    KnowledgeDocument,
    LiveUpdateEvent,
    ModelMetadata,
    Product,
    ProductAffinity,
    PromotionRecommendation,
    Region,
    SessionToken,
    Transaction,
    User,
)
from app.security import hash_password


CITIES = [
    ("HYD", "Hyderabad", "Telangana", "South", 14, 1.12),
    ("BLR", "Bengaluru", "Karnataka", "South", 18, 1.24),
    ("CHN", "Chennai", "Tamil Nadu", "South", 12, 1.05),
    ("MUM", "Mumbai", "Maharashtra", "West", 20, 1.28),
    ("DEL", "Delhi", "Delhi NCR", "North", 19, 1.22),
    ("VJA", "Vijayawada", "Andhra Pradesh", "South", 7, 0.94),
]

CATEGORIES = {
    "Electronics": {
        "brands": ["BoAt", "Sony", "JBL", "Noise", "LG", "Philips"],
        "items": ["Smart Speaker", "4K Soundbar", "Wireless Earbuds", "Smartwatch Pro", "Portable Projector", "Gaming Monitor", "Bluetooth Neckband", "Streaming Stick"],
        "price_range": (1800, 32000),
        "margin_range": (0.18, 0.34),
        "min_margin": 12.0,
        "perishable": False,
    },
    "Smartphones": {
        "brands": ["OnePlus", "Samsung", "Xiaomi", "Realme", "Vivo", "Nothing"],
        "items": ["5G Nord Edition", "Galaxy M-Series", "Redmi Note Pro", "Narzo Turbo", "V-Series Camera Phone", "Phone 2a Lite", "Foldable Flagship", "Budget 5G Phone"],
        "price_range": (11999, 64999),
        "margin_range": (0.08, 0.19),
        "min_margin": 8.0,
        "perishable": False,
    },
    "Accessories": {
        "brands": ["Anker", "Belkin", "Spigen", "Portronics", "Ambrane", "Logitech"],
        "items": ["65W GaN Charger", "MagSafe Power Bank", "Braided USB-C Cable", "Laptop Sleeve", "Wireless Mouse", "Mechanical Keyboard", "Phone Armor Case", "USB-C Hub"],
        "price_range": (499, 4499),
        "margin_range": (0.34, 0.56),
        "min_margin": 18.0,
        "perishable": False,
    },
    "Fashion": {
        "brands": ["FabIndia", "Wrogn", "Allen Solly", "Biba", "Manyavar", "US Polo"],
        "items": ["Festive Kurta Set", "Linen Casual Shirt", "Slim Chinos", "Embroidered Dupatta", "Denim Jacket", "Ethnic Sherwani", "Cotton Polo Tee", "Summer Midi Dress"],
        "price_range": (899, 6499),
        "margin_range": (0.38, 0.58),
        "min_margin": 20.0,
        "perishable": False,
    },
    "Grocery": {
        "brands": ["Tata Sampann", "ITC Aashirvaad", "Fortune", "Organic Tattva", "Daawat", "Amul"],
        "items": ["Basmati Rice 5kg", "Cold-Pressed Mustard Oil", "Almonds Family Pack", "Premium Filter Coffee", "Organic Honey 1kg", "Whole Wheat Atta 10kg", "Ghee Tin 1L", "Masala Spice Box"],
        "price_range": (240, 1450),
        "margin_range": (0.10, 0.22),
        "min_margin": 9.0,
        "perishable": True,
    },
    "Home appliances": {
        "brands": ["Prestige", "Bajaj", "Havells", "IFB", "Dyson", "Atomberg"],
        "items": ["Air Fryer 4.5L", "BLDC Ceiling Fan", "Mixer Grinder 750W", "Induction Cooktop", "Robotic Vacuum", "Steam Iron", "Water Purifier", "Microwave Oven"],
        "price_range": (1999, 28999),
        "margin_range": (0.20, 0.36),
        "min_margin": 14.0,
        "perishable": False,
    },
    "Personal care": {
        "brands": ["Minimalist", "Mamaearth", "Forest Essentials", "Plum", "Nivea", "Biotique"],
        "items": ["Vitamin C Serum", "Sunscreen SPF 50", "Ayurvedic Hair Oil", "Gentle Face Wash", "Body Butter Gift Box", "Beard Grooming Kit", "Hydrating Night Cream", "Herbal Shampoo"],
        "price_range": (299, 2499),
        "margin_range": (0.40, 0.62),
        "min_margin": 22.0,
        "perishable": True,
    },
    "Sports": {
        "brands": ["Nivia", "Yonex", "Decathlon", "Cosco", "Boldfit", "Vector X"],
        "items": ["Badminton Racket Pro", "Yoga Mat 8mm", "Cricket Willow Bat", "Adjustable Dumbbells", "Football Match Grade", "Hydration Flask 1L", "Resistance Band Set", "Cycling Helmet"],
        "price_range": (599, 7999),
        "margin_range": (0.28, 0.46),
        "min_margin": 15.0,
        "perishable": False,
    },
    "Footwear": {
        "brands": ["Bata", "Campus", "Puma", "Red Tape", "Metro", "Woodland"],
        "items": ["Running Sneakers", "Leather Loafers", "Festive Mojaris", "Trekking Boots", "Cushioned Walking Shoes", "Casual Slip-Ons", "Formal Oxford Shoes", "Sports Sandals"],
        "price_range": (999, 5999),
        "margin_range": (0.32, 0.52),
        "min_margin": 18.0,
        "perishable": False,
    },
}

SEGMENTS_SPEC = [
    {
        "code": "LOYAL",
        "name": "Loyal customers",
        "description": "High repeat purchase cadence, strong brand affinity, moderate sensitivity to targeted bundles.",
        "recommended_strategy": "Target with 10%-20% loyalty perks and cross-sell high-affinity accessories without deep margin erosion.",
        "discount_sensitivity": 0.48,
        "preferred_categories": ["Electronics", "Home appliances", "Personal care", "Grocery"],
        "weight": 0.18,
    },
    {
        "code": "PRICE_SENSITIVE",
        "name": "Price-sensitive customers",
        "description": "Strong elasticity to percentage discounts; converts sharply during festive and clearance promos.",
        "recommended_strategy": "Use 20%-35% discounts on high-margin excess stock (Fashion, Accessories, Footwear) to maximize volume.",
        "discount_sensitivity": 0.92,
        "preferred_categories": ["Fashion", "Grocery", "Footwear", "Accessories"],
        "weight": 0.24,
    },
    {
        "code": "PREMIUM",
        "name": "Premium customers",
        "description": "High average order value, low discount reliance, prioritizes flagship Electronics and Smartphones.",
        "recommended_strategy": "Preserve brand equity: cap discounts at <=15%-20% and focus on new launches and premium SKUs with healthy stock.",
        "discount_sensitivity": 0.22,
        "preferred_categories": ["Smartphones", "Electronics", "Home appliances", "Fashion"],
        "weight": 0.14,
    },
    {
        "code": "NEW",
        "name": "New customers",
        "description": "Recently acquired shoppers with 1-2 orders; responsive to introductory offers in Personal care & Accessories.",
        "recommended_strategy": "Offer controlled 10%-20% onboarding promotions on well-stocked entry SKUs to drive second purchase.",
        "discount_sensitivity": 0.66,
        "preferred_categories": ["Personal care", "Accessories", "Fashion", "Sports"],
        "weight": 0.16,
    },
    {
        "code": "INACTIVE",
        "name": "Inactive customers",
        "description": "Lapsed shoppers (>60 days since last order) requiring strong win-back incentives on excess stock.",
        "recommended_strategy": "Deploy selective win-back offers (20%-30%) strictly on high-margin, excess-stock items.",
        "discount_sensitivity": 0.78,
        "preferred_categories": ["Fashion", "Footwear", "Sports", "Personal care"],
        "weight": 0.13,
    },
    {
        "code": "FREQUENT",
        "name": "Frequent shoppers",
        "description": "High transaction frequency across everyday categories (Grocery, Personal care, Sports).",
        "recommended_strategy": "Run shallow 5%-15% basket-builder promos only when inventory buffer comfortably exceeds normal demand.",
        "discount_sensitivity": 0.58,
        "preferred_categories": ["Grocery", "Personal care", "Sports", "Accessories"],
        "weight": 0.15,
    },
]

SEASONS = [
    ("Diwali", 1.48),
    ("Sankranti", 1.28),
    ("Christmas", 1.25),
    ("Summer Sale", 1.22),
    ("Festive Shopping", 1.32),
    ("Regular", 1.00),
]

def bootstrap_initial_admin(db: Session) -> User | None:
    """Create initial admin account from env settings ONLY if no admin account exists yet."""
    existing_admin = db.query(User).filter(User.role == "admin").first()
    if existing_admin is not None:
        return None

    if not settings.initial_admin_password:
        return None

    uname = settings.initial_admin_username.strip().lower()
    email = settings.initial_admin_email.strip().lower()
    existing_same = db.query(User).filter(User.username == uname).first()
    if existing_same is not None:
        return None

    admin_user = User(
        username=uname,
        email=email,
        full_name="Platform Administrator",
        role="admin",
        password_hash=hash_password(settings.initial_admin_password),
        is_active=True,
        must_change_password=True,
    )
    db.add(admin_user)
    db.flush()
    db.add(
        AuditLog(
            actor_username="system",
            actor_role="system",
            action="INITIAL_ADMIN_BOOTSTRAPPED",
            entity_type="user",
            entity_id=uname,
            severity="INFO",
            details_json=json.dumps({"must_change_password": True}),
        )
    )
    db.commit()
    db.refresh(admin_user)
    return admin_user


def get_role_seed_users_spec() -> list[tuple[str, str, str, str, str]]:
    """Return optional non-admin role accounts whose passwords are provided via environment variables."""
    candidates = [
        ("marketing", "marketing@promosync.local", "Rohan Verma (Marketing Manager)", "marketing_manager", settings.demo_marketing_password),
        ("inventory", "inventory@promosync.local", "Karthik Reddy (Inventory Manager)", "inventory_manager", settings.demo_inventory_password),
        ("approver", "approver@promosync.local", "Meera Nair (Campaign Approver)", "campaign_approver", settings.demo_approver_password),
        ("analyst", "analyst@promosync.local", "Vikram Patel (Business Analyst)", "business_analyst", settings.demo_analyst_password),
    ]
    return [(u, e, fn, r, pw) for u, e, fn, r, pw in candidates if pw]


def _compute_stock_status(physical_stock: int, reorder_point: int, max_capacity: int) -> str:
    if physical_stock <= reorder_point:
        return "LOW_STOCK"
    if physical_stock >= int(max_capacity * 0.72):
        return "EXCESS_STOCK"
    return "HEALTHY"


def seed_database_if_empty(db: Session) -> bool:
    """Populate database idempotently if empty. Returns True if seeding ran."""
    existing_products = db.query(Product).count()
    existing_users = db.query(User).count()
    if existing_products > 0 and existing_users > 0:
        return False

    rng = np.random.default_rng(settings.random_seed)

    # 1. Users: bootstrap initial admin (if env var set & no admin exists) + optional env-configured role accounts
    bootstrap_initial_admin(db)
    user_map: dict[str, User] = {}
    for username, email, full_name, role, password in get_role_seed_users_spec():
        existing = db.query(User).filter(User.username == username).first()
        if not existing:
            u = User(
                username=username,
                email=email,
                full_name=full_name,
                role=role,
                password_hash=hash_password(password),
                is_active=True,
                must_change_password=False,
            )
            db.add(u)
            db.flush()
            user_map[username] = u
        else:
            if not existing.email:
                existing.email = email
            user_map[username] = existing

    # 2. Regions (6 Indian cities)
    regions: list[Region] = []
    for code, city_name, state, zone, store_count, demand_idx in CITIES:
        reg = Region(
            code=code,
            city_name=city_name,
            state=state,
            zone=zone,
            store_count=store_count,
            base_demand_index=demand_idx,
        )
        db.add(reg)
        regions.append(reg)
    db.flush()

    # 3. Customer Segments (6 segments)
    segments: list[CustomerSegment] = []
    for spec in SEGMENTS_SPEC:
        seg = CustomerSegment(
            code=spec["code"],
            name=spec["name"],
            description=spec["description"],
            recommended_strategy=spec["recommended_strategy"],
            discount_sensitivity=spec["discount_sensitivity"],
            preferred_categories_json=json.dumps(spec["preferred_categories"]),
        )
        db.add(seg)
        segments.append(seg)
    db.flush()

    # 4. Products (144 products across 9 categories = 16 per category)
    products: list[Product] = []
    sku_counter = 1001
    for cat_name, cfg in CATEGORIES.items():
        for i in range(16):
            brand = cfg["brands"][i % len(cfg["brands"])]
            item = cfg["items"][i % len(cfg["items"])]
            variant = "Pro" if i >= 8 else "Core"
            price_low, price_high = cfg["price_range"]
            selling_price = float(round(rng.uniform(price_low, price_high), -1) - 1)
            if selling_price < 199:
                selling_price = float(round(rng.uniform(price_low, price_high), 0))
            margin_low, margin_high = cfg["margin_range"]
            # Force some tight-margin products on index 15 so optimizer must refuse deep discounts
            if i == 15:
                margin_pct = max(0.06, margin_low - 0.03)
            else:
                margin_pct = float(rng.uniform(margin_low, margin_high))
            unit_cost = round(selling_price * (1.0 - margin_pct), 2)
            prod = Product(
                sku=f"SKU-{sku_counter}",
                name=f"{brand} {item} ({variant})",
                category=cat_name,
                brand=brand,
                selling_price=selling_price,
                unit_cost=unit_cost,
                min_margin_pct=cfg["min_margin"],
                is_perishable=cfg["perishable"],
                lead_time_days=int(rng.integers(3, 14)),
            )
            db.add(prod)
            products.append(prod)
            sku_counter += 1
    db.flush()

    # 5. Customers (5,000 synthetic customers)
    seg_weights = np.array([s["weight"] for s in SEGMENTS_SPEC])
    seg_weights = seg_weights / seg_weights.sum()
    reg_weights = np.array([0.16, 0.21, 0.14, 0.22, 0.19, 0.08])

    cust_seg_indices = rng.choice(len(segments), size=5000, p=seg_weights)
    cust_reg_indices = rng.choice(len(regions), size=5000, p=reg_weights)

    customers_payload = []
    for idx in range(5000):
        s_idx = int(cust_seg_indices[idx])
        r_idx = int(cust_reg_indices[idx])
        spec = SEGMENTS_SPEC[s_idx]
        seg = segments[s_idx]
        reg = regions[r_idx]
        pref_cat = spec["preferred_categories"][int(rng.integers(0, len(spec["preferred_categories"])))]

        if spec["code"] == "INACTIVE":
            recency = int(rng.integers(65, 175))
            freq = int(rng.integers(1, 4))
            aov = float(round(rng.uniform(900, 3800), 2))
        elif spec["code"] == "NEW":
            recency = int(rng.integers(1, 25))
            freq = int(rng.integers(1, 3))
            aov = float(round(rng.uniform(1100, 4200), 2))
        elif spec["code"] == "PREMIUM":
            recency = int(rng.integers(3, 35))
            freq = int(rng.integers(5, 16))
            aov = float(round(rng.uniform(6500, 26000), 2))
        elif spec["code"] == "FREQUENT":
            recency = int(rng.integers(1, 16))
            freq = int(rng.integers(10, 28))
            aov = float(round(rng.uniform(800, 2900), 2))
        elif spec["code"] == "LOYAL":
            recency = int(rng.integers(2, 24))
            freq = int(rng.integers(7, 20))
            aov = float(round(rng.uniform(2200, 7500), 2))
        else:  # PRICE_SENSITIVE
            recency = int(rng.integers(5, 48))
            freq = int(rng.integers(3, 12))
            aov = float(round(rng.uniform(750, 3200), 2))

        sens = float(np.clip(spec["discount_sensitivity"] + rng.normal(0, 0.08), 0.1, 0.98))
        customers_payload.append(
            {
                "customer_code": f"CUST-{idx + 1:05d}",
                "region_id": reg.id,
                "segment_id": seg.id,
                "recency_days": recency,
                "frequency": freq,
                "monetary_value": round(freq * aov, 2),
                "avg_order_value": aov,
                "discount_sensitivity": round(sens, 3),
                "preferred_category": pref_cat,
            }
        )
    db.bulk_insert_mappings(Customer, customers_payload)
    db.flush()

    # Update aggregate stats on segments from customers
    for s_idx, seg in enumerate(segments):
        matching = [c for c in customers_payload if c["segment_id"] == seg.id]
        seg.customer_count = len(matching)
        seg.avg_recency_days = round(float(np.mean([c["recency_days"] for c in matching])), 1)
        seg.avg_frequency = round(float(np.mean([c["frequency"] for c in matching])), 1)
        seg.avg_monetary = round(float(np.mean([c["monetary_value"] for c in matching])), 2)
        seg.avg_order_value = round(float(np.mean([c["avg_order_value"] for c in matching])), 2)

    # Fetch customer IDs for transactions
    cust_rows = db.query(Customer.id, Customer.region_id, Customer.segment_id, Customer.discount_sensitivity, Customer.preferred_category).all()

    # Group products by category for realistic affinity transactions
    prods_by_cat: dict[str, list[Product]] = {}
    for p in products:
        prods_by_cat.setdefault(p.category, []).append(p)

    # 6. Inventory (864 records: 144 products x 6 regions)
    inv_payload = []
    for p_idx, prod in enumerate(products):
        for r_idx, reg in enumerate(regions):
            max_cap = int(rng.integers(320, 720))
            reorder_pt = int(rng.integers(28, 55))
            safety = int(max(12, reorder_pt * 0.55))
            # Create deliberate low-stock and excess-stock archetypes
            archetype_roll = (p_idx * 7 + r_idx * 3) % 10
            if archetype_roll in (0, 1):  # LOW_STOCK (~20%)
                phys = int(rng.integers(6, reorder_pt))
            elif archetype_roll in (7, 8, 9):  # EXCESS_STOCK (~30%)
                phys = int(rng.integers(int(max_cap * 0.74), max_cap))
            else:  # HEALTHY (~50%)
                phys = int(rng.integers(reorder_pt + 35, int(max_cap * 0.65)))

            avg_daily = round(float(rng.uniform(1.8, 6.5) * reg.base_demand_index), 2)
            inv_payload.append(
                {
                    "product_id": prod.id,
                    "region_id": reg.id,
                    "physical_stock": phys,
                    "reserved_stock": 0,
                    "safety_stock": safety,
                    "reorder_point": reorder_pt,
                    "max_capacity": max_cap,
                    "avg_daily_non_promo_demand": avg_daily,
                    "stock_status": _compute_stock_status(phys, reorder_pt, max_cap),
                    "version": 1,
                }
            )
    db.bulk_insert_mappings(Inventory, inv_payload)
    db.flush()

    # 7. Demand signals (6 regions x 9 categories = 54 rows)
    season_choices = ["Diwali", "Sankranti", "Christmas", "Summer Sale", "Festive Shopping"]
    ds_payload = []
    for reg in regions:
        for cat_idx, cat_name in enumerate(CATEGORIES.keys()):
            season_name = "Festive Shopping" if cat_idx % 2 == 0 else "Diwali"
            mult = dict(SEASONS)[season_name]
            d_idx = round(float(np.clip(reg.base_demand_index + rng.normal(0.02, 0.12), 0.75, 1.65)), 3)
            ds_payload.append(
                {
                    "region_id": reg.id,
                    "category": cat_name,
                    "season_name": season_name,
                    "demand_index": d_idx,
                    "seasonal_multiplier": mult,
                    "trend_note": f"{reg.city_name} {cat_name} index {d_idx:.2f}x under {season_name} demand cycle.",
                }
            )
    db.bulk_insert_mappings(DemandSignal, ds_payload)
    db.flush()

    # 8. Product Affinity (segment x product = 864 rows)
    aff_payload = []
    seg_by_id = {s.id: s for s in segments}
    for seg in segments:
        pref_cats = set(json.loads(seg.preferred_categories_json))
        for p_idx, prod in enumerate(products):
            base_aff = 0.78 if prod.category in pref_cats else 0.34
            score = round(float(np.clip(base_aff + rng.normal(0.0, 0.11), 0.12, 0.98)), 3)
            co_prod = products[(p_idx + 17) % len(products)]
            aff_payload.append(
                {
                    "segment_id": seg.id,
                    "product_id": prod.id,
                    "affinity_score": score,
                    "purchase_share": round(score * 0.24, 3),
                    "avg_discount_taken": round(seg.discount_sensitivity * 22.0, 1),
                    "co_purchase_sku": co_prod.sku,
                }
            )
    db.bulk_insert_mappings(ProductAffinity, aff_payload)
    db.flush()

    # 9. Transactions (30,000 synthetic transactions over last 180 days)
    today = date(2026, 12, 14)
    start_window = today - timedelta(days=180)
    tx_payload = []
    n_tx = 30000
    rand_cust_idx = rng.integers(0, len(cust_rows), size=n_tx)
    rand_days = rng.integers(0, 180, size=n_tx)

    for t_i in range(n_tx):
        c_id, r_id, s_id, disc_sens, pref_cat = cust_rows[int(rand_cust_idx[t_i])]
        tx_dt = start_window + timedelta(days=int(rand_days[t_i]))

        # Pick preferred category 68% of time
        if rng.random() < 0.68 and pref_cat in prods_by_cat:
            cat_list = prods_by_cat[pref_cat]
        else:
            cat_list = products
        prod = cat_list[int(rng.integers(0, len(cat_list)))]

        # Season assignment by month/day
        m = tx_dt.month
        if m == 10 or (m == 11 and tx_dt.day <= 15):
            season_name = "Diwali"
        elif m == 12:
            season_name = "Christmas"
        elif m in (4, 5, 6):
            season_name = "Summer Sale"
        elif m == 1 and tx_dt.day <= 20:
            season_name = "Sankranti"
        elif m in (8, 9, 11):
            season_name = "Festive Shopping"
        else:
            season_name = "Regular"

        was_promo = bool(rng.random() < (0.25 + 0.35 * disc_sens))
        disc_pct = float(rng.choice([5, 10, 15, 20, 25, 30])) if was_promo else 0.0
        qty = int(rng.integers(1, 4) + (1 if was_promo and disc_sens > 0.6 else 0))
        u_price = round(prod.selling_price * (1.0 - disc_pct / 100.0), 2)
        tx_payload.append(
            {
                "tx_code": f"TX-{t_i + 1:06d}",
                "customer_id": c_id,
                "product_id": prod.id,
                "region_id": r_id,
                "tx_date": tx_dt,
                "quantity": qty,
                "unit_price": u_price,
                "discount_pct": disc_pct,
                "revenue": round(u_price * qty, 2),
                "season_name": season_name,
                "was_promoted": was_promo,
            }
        )
    db.bulk_insert_mappings(Transaction, tx_payload)
    db.flush()

    # 10. Historical Promotions (2,400 chronological 7-day campaigns across past 180 days)
    # Build affinity lookup & demand index lookup
    aff_lookup = {(a["segment_id"], a["product_id"]): a["affinity_score"] for a in aff_payload}
    ds_lookup = {(d["region_id"], d["category"]): d["demand_index"] for d in ds_payload}
    reg_by_id = {r.id: r for r in regions}

    hist_payload = []
    n_hist = 2400
    for h_i in range(n_hist):
        # Strictly chronological ordering across 24 weeks
        week_idx = int((h_i / n_hist) * 24)
        s_dt = start_window + timedelta(days=week_idx * 7 + int(rng.integers(0, 3)))
        e_dt = s_dt + timedelta(days=6)

        prod = products[int(rng.integers(0, len(products)))]
        reg = regions[int(rng.integers(0, len(regions)))]
        seg = segments[int(rng.integers(0, len(segments)))]

        season_name, seas_mult = SEASONS[int(rng.integers(0, len(SEASONS)))]
        disc_pct = float(rng.choice([0, 5, 10, 15, 20, 25, 30, 35, 40, 45]))

        reg_idx = ds_lookup.get((reg.id, prod.category), reg.base_demand_index)
        aff_score = aff_lookup.get((seg.id, prod.id), 0.5)

        # Prior 7d / 28d city-wide sales across stores (strictly pre-campaign!)
        price_factor = max(0.45, 1.45 - np.log10(max(prod.selling_price, 200)) * 0.22)
        store_scale = max(1.8, reg.store_count * 0.22)
        prev_28d_avg = round(float(np.clip(22.0 * store_scale * price_factor * reg_idx * (0.65 + aff_score) + rng.normal(0, 5.0), 18.0, 260.0)), 2)
        prev_7d = round(float(np.clip(prev_28d_avg * rng.uniform(0.84, 1.18), 15.0, 290.0)), 2)
        hist_lift = round(float(np.clip(1.12 + seg.discount_sensitivity * 0.55 + rng.normal(0, 0.08), 0.98, 2.05)), 3)

        # Realistic demand response function with diminishing returns & interaction effects
        disc_rate = disc_pct / 100.0
        elasticity = 1.1 + 3.0 * seg.discount_sensitivity * aff_score
        promo_lift = 1.0 + elasticity * (disc_rate ** 0.78) * 1.95
        if prod.category == "Smartphones" and disc_pct > 25:
            promo_lift *= 0.90
        base_demand = 0.55 * prev_7d + 0.45 * prev_28d_avg
        expected = base_demand * promo_lift * (0.72 + 0.28 * reg_idx) * (0.68 + 0.32 * seas_mult) * (0.75 + 0.35 * aff_score)
        realized_units = float(round(max(5.0, expected + rng.normal(0, max(3.0, expected * 0.07))), 1))

        disc_price = prod.selling_price * (1.0 - disc_rate)
        rev = round(disc_price * realized_units, 2)
        profit = round((disc_price - prod.unit_cost) * realized_units - (2500.0 if disc_pct > 0 else 0.0), 2)

        hist_payload.append(
            {
                "promo_code": f"HP-{h_i + 1:05d}",
                "product_id": prod.id,
                "region_id": reg.id,
                "segment_id": seg.id,
                "start_date": s_dt,
                "end_date": e_dt,
                "season_name": season_name,
                "discount_pct": disc_pct,
                "prev_7d_units": prev_7d,
                "prev_28d_avg_7d_units": prev_28d_avg,
                "regional_demand_index": reg_idx,
                "seasonal_multiplier": seas_mult,
                "affinity_score": aff_score,
                "hist_campaign_avg_lift": hist_lift,
                "realized_7d_units": realized_units,
                "realized_revenue": rev,
                "realized_profit": profit,
            }
        )
    db.bulk_insert_mappings(HistoricalPromotion, hist_payload)
    db.flush()

    # 11. Seed 2 initial campaigns (1 APPROVED with active reservation on excess stock, 1 PENDING_APPROVAL)
    excess_inv = db.query(Inventory).filter(Inventory.stock_status == "EXCESS_STOCK").first()
    healthy_inv = db.query(Inventory).filter(Inventory.stock_status == "HEALTHY").first()
    price_seg = db.query(CustomerSegment).filter(CustomerSegment.code == "PRICE_SENSITIVE").first()
    loyal_seg = db.query(CustomerSegment).filter(CustomerSegment.code == "LOYAL").first()
    mkt_user = user_map.get("marketing")
    app_user = user_map.get("approver")

    if mkt_user and app_user and excess_inv and price_seg:
        p1 = db.get(Product, excess_inv.product_id)
        disc1 = 20.0
        res_units = min(45, max(10, excess_inv.physical_stock - excess_inv.safety_stock - 25))
        dp1 = p1.selling_price * (1.0 - disc1 / 100.0)
        gm1 = round((dp1 - p1.unit_cost) / dp1 * 100.0, 2)
        c1 = Campaign(
            campaign_code="CMP-2026-001",
            name=f"Festive Clearance — {p1.name[:45]}",
            product_id=p1.id,
            region_id=excess_inv.region_id,
            segment_id=price_seg.id,
            season_name="Festive Shopping",
            discount_pct=disc1,
            marketing_cost=2500.0,
            start_date=date(2026, 12, 15),
            end_date=date(2026, 12, 21),
            status="APPROVED",
            forecast_expected_units=float(res_units),
            forecast_conservative_units=float(max(5, int(res_units * 0.86))),
            reserved_units=res_units,
            forecast_revenue=round(dp1 * res_units, 2),
            forecast_incremental_profit=round((dp1 - p1.unit_cost) * res_units * 0.35, 2),
            gross_margin_pct=gm1,
            is_synthetic_forecast=True,
            realized_units=None,
            guardrail_summary="All business guardrails passed (excess stock clearance).",
            created_by_id=mkt_user.id,
        )
        db.add(c1)
        db.flush()
        excess_inv.reserved_stock += res_units
        excess_inv.version += 1
        db.add(
            CampaignReservation(
                campaign_id=c1.id,
                inventory_id=excess_inv.id,
                reserved_units=res_units,
                status="ACTIVE",
            )
        )
        db.add(
            CampaignDecision(
                campaign_id=c1.id,
                decided_by_id=app_user.id,
                decision="APPROVED",
                reason="Initial festive clearance approved for excess inventory region.",
            )
        )

    if mkt_user and healthy_inv and loyal_seg:
        p2 = db.get(Product, healthy_inv.product_id)
        disc2 = 10.0
        dp2 = p2.selling_price * (1.0 - disc2 / 100.0)
        gm2 = round((dp2 - p2.unit_cost) / dp2 * 100.0, 2)
        c2 = Campaign(
            campaign_code="CMP-2026-002",
            name=f"Loyalty Booster — {p2.name[:45]}",
            product_id=p2.id,
            region_id=healthy_inv.region_id,
            segment_id=loyal_seg.id,
            season_name="Christmas",
            discount_pct=disc2,
            marketing_cost=2500.0,
            start_date=date(2026, 12, 16),
            end_date=date(2026, 12, 22),
            status="PENDING_APPROVAL",
            forecast_expected_units=34.0,
            forecast_conservative_units=29.0,
            reserved_units=0,
            forecast_revenue=round(dp2 * 34.0, 2),
            forecast_incremental_profit=round((dp2 - p2.unit_cost) * 11.0, 2),
            gross_margin_pct=gm2,
            is_synthetic_forecast=True,
            realized_units=None,
            guardrail_summary="Awaiting campaign approver review.",
            created_by_id=mkt_user.id,
        )
        db.add(c2)
        db.flush()
        db.add(
            CampaignDecision(
                campaign_id=c2.id,
                decided_by_id=mkt_user.id,
                decision="SUBMITTED",
                reason="Proposed 10% loyalty boost for Christmas shopping window.",
            )
        )

    db.add(
        LiveUpdateEvent(
            event_type="SYSTEM_INITIALIZED",
            summary="PromoSync AI synthetic dataset seeded (5,000 customers, 144 products, 30,000 transactions).",
            payload_json=json.dumps({"seed": settings.random_seed, "customers": 5000, "products": len(products)}),
        )
    )
    db.add(
        AuditLog(
            actor_username="system",
            actor_role="admin",
            action="DATASET_SEEDED",
            entity_type="database",
            entity_id="promosync",
            severity="INFO",
            details_json=json.dumps({"customers": 5000, "products": len(products), "transactions": n_tx}),
        )
    )

    db.commit()
    return True


def reset_demo_data(db: Session, actor_username: str = "admin", reason: str = "Developer reset") -> dict:
    """Explicit developer-only reset clearing all operational & synthetic tables and re-seeding."""
    # Delete in dependency-safe order
    for model in [
        CampaignDecision,
        CampaignReservation,
        Campaign,
        PromotionRecommendation,
        KnowledgeChunk,
        KnowledgeDocument,
        LiveUpdateEvent,
        AuditLog,
        HistoricalPromotion,
        Transaction,
        ProductAffinity,
        DemandSignal,
        Inventory,
        Customer,
        CustomerSegment,
        Product,
        Region,
        SessionToken,
        ModelMetadata,
    ]:
        db.query(model).delete()
    db.commit()

    seed_database_if_empty(db)
    db.add(
        AuditLog(
            actor_username=actor_username,
            actor_role="admin",
            action="DEV_DEMO_RESET",
            entity_type="database",
            entity_id="all",
            severity="WARNING",
            details_json=json.dumps({"reason": reason, "timestamp": datetime.now(timezone.utc).isoformat()}),
        )
    )
    db.commit()
    return {"status": "reset_complete", "reason": reason}
