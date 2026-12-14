"""Retail Knowledge Graph using NetworkX with optional Neo4j driver synchronization."""

import json
import re
import networkx as nx
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (
    CustomerSegment,
    DemandSignal,
    Inventory,
    Product,
    ProductAffinity,
    Region,
)


STOPWORDS = {
    "the", "and", "for", "are", "what", "when", "where", "which", "who", "how", "why",
    "can", "could", "should", "would", "does", "did", "with", "from", "into", "about",
    "this", "that", "these", "those", "there", "their", "have", "has", "had", "will",
    "not", "only", "all", "any", "our", "your", "minimum", "maximum", "rule", "rules",
    "tell", "show", "explain", "today", "run", "use", "using", "offer", "offers",
    "customer", "customers", "shopper", "shoppers", "segment", "segments",
    "product", "products", "category", "categories", "city", "cities", "region", "regions",
    "promotion", "promotions", "discount", "discounts", "price", "value", "core", "pro",
}

SEASON_TOP_CATEGORIES = {
    "Diwali": ["Electronics", "Smartphones", "Fashion", "Home appliances"],
    "Sankranti": ["Fashion", "Grocery", "Home appliances"],
    "Christmas": ["Accessories", "Personal care", "Footwear"],
    "Summer Sale": ["Home appliances", "Fashion", "Sports"],
    "Festive Shopping": ["Electronics", "Fashion", "Footwear", "Accessories"],
}

ENTITY_KEYWORD_MAP = {
    "margin": "POL:MARGIN_FLOOR",
    "floor": "POL:MARGIN_FLOOR",
    "guardrail": "POL:MARGIN_FLOOR",
    "guardrails": "POL:MARGIN_FLOOR",
    "stockout": "POL:STOCKOUT_LOCK",
    "low-stock": "POL:STOCKOUT_LOCK",
    "low_stock": "POL:STOCKOUT_LOCK",
    "overlap": "POL:OVERLAP_LOCK",
    "overlapping": "POL:OVERLAP_LOCK",
    "premium": "SEG:PREMIUM",
    "loyal": "SEG:LOYAL",
    "price-sensitive": "SEG:PRICE_SENSITIVE",
    "frequent": "SEG:FREQUENT",
    "inactive": "SEG:INACTIVE",
    "diwali": "SEAS:Diwali",
    "sankranti": "SEAS:Sankranti",
    "christmas": "SEAS:Christmas",
    "summer": "SEAS:Summer Sale",
    "festive": "SEAS:Festive Shopping",
}


def _optional_neo4j_sync(nodes: list[dict], edges: list[dict]) -> dict:
    """Optionally push graph snapshot to Neo4j if configured and neo4j package is available."""
    if not settings.neo4j_uri:
        return {"neo4j_configured": False, "neo4j_synced": False, "engine": "NetworkX (In-Memory Graph)"}

    try:
        from neo4j import GraphDatabase  # type: ignore

        driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(settings.neo4j_user or "neo4j", settings.neo4j_password or "neo4j"),
        )
        with driver.session() as session:
            session.run("MATCH (n:PromoSyncNode) DETACH DELETE n")
            for n in nodes[:250]:
                session.run(
                    "CREATE (n:PromoSyncNode {id: $id, label: $label, type: $type})",
                    id=n["id"],
                    label=n["label"],
                    type=n["type"],
                )
            for e in edges[:400]:
                session.run(
                    "MATCH (a:PromoSyncNode {id: $src}), (b:PromoSyncNode {id: $dst}) "
                    "CREATE (a)-[:REL {relation: $rel}]->(b)",
                    src=e["source"],
                    dst=e["target"],
                    rel=e["relation"],
                )
        driver.close()
        return {"neo4j_configured": True, "neo4j_synced": True, "engine": "Neo4j + NetworkX"}
    except Exception as exc:
        return {
            "neo4j_configured": True,
            "neo4j_synced": False,
            "engine": "NetworkX (Neo4j unavailable, graceful fallback)",
            "neo4j_note": str(exc),
        }


def build_retail_knowledge_graph(db: Session, extra_product_id: int | None = None) -> tuple[nx.DiGraph, dict]:
    """Build a multi-entity Retail Knowledge Graph from live database records."""
    G = nx.DiGraph()

    regions = db.query(Region).all()
    segments = db.query(CustomerSegment).all()
    signals = db.query(DemandSignal).all()

    # Policy nodes
    policies = [
        ("POL:MARGIN_FLOOR", "Min 12% Gross Margin Guardrail", "Policy"),
        ("POL:STOCKOUT_LOCK", "Zero Low-Stock Discounting Rule", "Policy"),
        ("POL:OVERLAP_LOCK", "Single Approved Campaign per SKU+City", "Policy"),
        ("POL:PREMIUM_CAP", "Max 25% Discount for Premium Segment", "Policy"),
    ]
    for pid, label, ntype in policies:
        G.add_node(pid, label=label, type=ntype)

    # Region nodes
    for r in regions:
        G.add_node(f"REG:{r.code}", label=r.city_name, type="Region", demand_index=r.base_demand_index)

    # Category nodes
    categories = sorted({ds.category for ds in signals})
    for cat in categories:
        G.add_node(f"CAT:{cat}", label=cat, type="Category")
        G.add_edge(f"CAT:{cat}", "POL:MARGIN_FLOOR", relation="GOVERNED_BY")

    # Season nodes & top seasonal categories
    for season_name, cats in SEASON_TOP_CATEGORIES.items():
        s_node = f"SEAS:{season_name}"
        G.add_node(s_node, label=season_name, type="Season")
        for cat in cats:
            if f"CAT:{cat}" in G:
                G.add_edge(s_node, f"CAT:{cat}", relation="SEASONAL_UPLIFT")

    # Demand signal edges: Region -> Category
    for ds in signals:
        reg = next((r for r in regions if r.id == ds.region_id), None)
        if reg:
            G.add_edge(
                f"REG:{reg.code}",
                f"CAT:{ds.category}",
                relation=f"DEMAND_{ds.demand_index:.2f}x",
                season=ds.season_name,
            )

    # Segment nodes & Category preferences
    for seg in segments:
        s_node = f"SEG:{seg.code}"
        G.add_node(s_node, label=seg.name, type="Segment", sensitivity=seg.discount_sensitivity)
        for pcat in json.loads(seg.preferred_categories_json):
            if f"CAT:{pcat}" in G:
                G.add_edge(s_node, f"CAT:{pcat}", relation="PREFERS")
        if seg.code == "PREMIUM":
            G.add_edge(s_node, "POL:PREMIUM_CAP", relation="GOVERNED_BY")

    # Top excess & low stock products + any explicitly focused product
    inv_rows = (
        db.query(Inventory, Product, Region)
        .join(Product, Inventory.product_id == Product.id)
        .join(Region, Inventory.region_id == Region.id)
        .filter(Inventory.stock_status.in_(["EXCESS_STOCK", "LOW_STOCK"]))
        .limit(36)
        .all()
    )
    if extra_product_id is not None:
        extra_rows = (
            db.query(Inventory, Product, Region)
            .join(Product, Inventory.product_id == Product.id)
            .join(Region, Inventory.region_id == Region.id)
            .filter(Inventory.product_id == extra_product_id)
            .all()
        )
        inv_rows = list(inv_rows) + list(extra_rows)

    for inv, prod, reg in inv_rows:
        p_node = f"PROD:{prod.sku}"
        if p_node not in G:
            G.add_node(p_node, label=f"{prod.sku} {prod.name[:32]}", type="Product", category=prod.category)
            G.add_edge(p_node, f"CAT:{prod.category}", relation="BELONGS_TO")
        G.add_edge(
            p_node,
            f"REG:{reg.code}",
            relation=f"{inv.stock_status} ({inv.physical_stock})",
        )
        if inv.stock_status == "LOW_STOCK":
            G.add_edge(p_node, "POL:STOCKOUT_LOCK", relation="PROTECTED_BY")

    # Top segment-product affinity edges for included products
    for pa, seg, prod in (
        db.query(ProductAffinity, CustomerSegment, Product)
        .join(CustomerSegment, ProductAffinity.segment_id == CustomerSegment.id)
        .join(Product, ProductAffinity.product_id == Product.id)
        .order_by(ProductAffinity.affinity_score.desc())
        .limit(60)
        .all()
    ):
        p_node = f"PROD:{prod.sku}"
        if p_node in G:
            G.add_edge(f"SEG:{seg.code}", p_node, relation=f"AFFINITY_{pa.affinity_score:.2f}")

    nodes_list = [{"id": n, **attrs} for n, attrs in G.nodes(data=True)]
    edges_list = [{"source": u, "target": v, **attrs} for u, v, attrs in G.edges(data=True)]
    sync_info = _optional_neo4j_sync(nodes_list, edges_list)

    meta = {
        **sync_info,
        "node_count": G.number_of_nodes(),
        "edge_count": G.number_of_edges(),
    }
    return G, meta


def query_graph_context(
    db: Session,
    query_text: str,
    *,
    product_id: int | None = None,
    region_id: int | None = None,
    segment_id: int | None = None,
    allow_default_fallback: bool = True,
) -> dict:
    """Find matching graph entities and return strictly relevant connected relationships."""
    G, meta = build_retail_knowledge_graph(db, extra_product_id=product_id)
    q_lower = query_text.lower()
    tokens = [
        tok for tok in re.findall(r"[a-z0-9_-]{3,}", q_lower)
        if tok not in STOPWORDS
    ]

    focus_nodes: list[str] = []
    if product_id is not None:
        prod = db.query(Product).filter(Product.id == product_id).first()
        if prod and f"PROD:{prod.sku}" in G:
            focus_nodes.append(f"PROD:{prod.sku}")
    if region_id is not None:
        reg = db.query(Region).filter(Region.id == region_id).first()
        if reg and f"REG:{reg.code}" in G:
            focus_nodes.append(f"REG:{reg.code}")
    if segment_id is not None:
        seg = db.query(CustomerSegment).filter(CustomerSegment.id == segment_id).first()
        if seg and f"SEG:{seg.code}" in G:
            focus_nodes.append(f"SEG:{seg.code}")

    matched_nodes = list(focus_nodes)

    # Explicit domain keyword mapping (high precision)
    for tok in tokens:
        mapped = ENTITY_KEYWORD_MAP.get(tok)
        if mapped and mapped in G and mapped not in matched_nodes:
            matched_nodes.append(mapped)

    # Match against node labels/IDs using exact word tokens (ignoring generic Policy hub text words)
    for nid, attrs in G.nodes(data=True):
        if nid.startswith("POL:"):
            continue  # Policy hubs are matched via ENTITY_KEYWORD_MAP only
        label_words = set(re.findall(r"[a-z0-9_-]{3,}", str(attrs.get("label", "")).lower()))
        id_tail = nid.split(":", 1)[-1].lower()
        if any(tok in label_words or tok == id_tail for tok in tokens):
            if nid not in matched_nodes:
                matched_nodes.append(nid)

    if not matched_nodes:
        if not allow_default_fallback:
            return {
                "meta": meta,
                "matched_nodes": [],
                "edges": [],
                "facts": [],
            }
        matched_nodes = [n for n in G.nodes() if n.startswith("REG:") or n.startswith("SEG:")][:6]

    matched_set = set(matched_nodes)
    facts: list[str] = []
    sub_nodes = set(matched_nodes)
    sub_edges = []
    seen_edges = set()

    def _add_edge(u: str, v: str, rel: str):
        key = (u, v, rel)
        if key in seen_edges:
            return
        seen_edges.add(key)
        sub_nodes.add(u)
        sub_nodes.add(v)
        sub_edges.append({"source": u, "target": v, "relation": rel})
        facts.append(f"{G.nodes[u].get('label', u)} --[{rel}]--> {G.nodes[v].get('label', v)}")

    # 1. Prioritize direct edges BETWEEN matched/focused entities first
    for u in matched_nodes:
        if u not in G:
            continue
        for _, v, data in G.out_edges(u, data=True):
            if v in matched_set:
                _add_edge(u, v, data.get("relation", "RELATED"))

    # 2. Add curated outgoing/incoming neighborhood edges without fanning out Policy hubs to unrelated nodes
    for nid in matched_nodes[:8]:
        if nid not in G:
            continue
        out_edges = list(G.out_edges(nid, data=True))
        for _, target, data in out_edges[:5]:
            _add_edge(nid, target, data.get("relation", "RELATED"))

        # Only pull incoming edges for specific focused/matched non-Policy nodes,
        # and avoid dumping arbitrary SKUs when user asked only about a city/category/policy
        if not nid.startswith("POL:"):
            in_limit = 3 if nid.startswith(("PROD:", "SEG:", "CAT:")) else 2
            for src, _, data in list(G.in_edges(nid, data=True))[:in_limit]:
                if src in matched_set or nid.startswith("PROD:"):
                    _add_edge(src, nid, data.get("relation", "RELATED"))

    return {
        "meta": meta,
        "matched_nodes": [{"id": n, **G.nodes[n]} for n in sub_nodes if n in G],
        "edges": sub_edges[:30],
        "facts": facts[:12],
    }
