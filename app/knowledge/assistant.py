"""Evidence-Based Business Assistant combining AI guardrails, TF-IDF RAG, Knowledge Graph, and live DB."""

from sqlalchemy.orm import Session

from app.knowledge.graph import query_graph_context
from app.knowledge.retriever import retrieve_relevant_chunks
from app.models import User
from app.security import log_audit
from app.services.dashboard import get_dashboard_overview
from app.services.guardrails import inspect_ai_query
from app.services.optimizer import evaluate_promotion_candidates


OPERATIONAL_QUERY_TERMS = {
    "campaign", "campaigns", "inventory", "stock", "low", "excess", "profit",
    "revenue", "forecast", "approval", "pending", "discount", "promotion",
    "promotions", "margin", "segment", "segments", "diwali", "sankranti",
    "christmas", "summer", "festive", "demand", "hyderabad", "bengaluru",
    "chennai", "mumbai", "delhi", "vijayawada", "sku", "random", "forest",
}


def answer_business_query(
    db: Session,
    *,
    query: str,
    user: User,
    product_id: int | None = None,
    region_id: int | None = None,
    segment_id: int | None = None,
    top_k: int = 4,
) -> dict:
    """Answer retail planning questions with security guardrails, RAG citations, graph facts, and live DB context."""
    guard = inspect_ai_query(query)
    if not guard.allowed:
        log_audit(
            db=db,
            actor_username=user.username,
            actor_role=user.role,
            action="AI_GUARDRAIL_BLOCKED",
            entity_type="assistant",
            entity_id="query",
            severity="SECURITY_BLOCK",
            details={"rule": guard.matched_rule, "query_snippet": query[:140]},
        )
        return {
            "blocked": True,
            "insufficient_evidence": False,
            "guardrail_rule": guard.matched_rule,
            "answer": guard.reason,
            "citations": [],
            "graph_facts": [],
            "live_context": {},
        }

    # 1. Retrieve grounded complete policy/playbook sections (thresholded)
    chunks = retrieve_relevant_chunks(db, guard.sanitized_query, top_k=top_k)

    # 2. Retrieve strictly relevant Knowledge Graph relations (no unrelated default fallback)
    graph_ctx = query_graph_context(
        db,
        guard.sanitized_query,
        product_id=product_id,
        region_id=region_id,
        segment_id=segment_id,
        allow_default_fallback=False,
    )

    # 3. Optional focused optimizer evaluation if SKU + Region + Segment are selected
    opt_summary = None
    if product_id and region_id and segment_id:
        opt_res = evaluate_promotion_candidates(
            db,
            product_id=product_id,
            region_id=region_id,
            segment_id=segment_id,
            persist_recommendation=False,
        )
        opt_summary = {
            "product": opt_res["product"]["name"],
            "city": opt_res["region"]["city_name"],
            "segment": opt_res["segment"]["name"],
            "decision_status": opt_res["decision_status"],
            "recommended_discount_pct": opt_res["recommended_discount_pct"],
            "rationale_summary": opt_res["rationale_summary"],
            "sellable_budget": opt_res["explanation"]["inventory_budget_breakdown"]["sellable_inventory_budget"],
        }

    q_words = set(guard.sanitized_query.lower().split())
    has_operational_intent = bool(q_words & OPERATIONAL_QUERY_TERMS)

    # 4. Insufficient evidence check: do NOT invent or dump unrelated facts if nothing matched
    if not chunks and not graph_ctx["facts"] and not opt_summary and not has_operational_intent:
        insufficient_msg = (
            "Insufficient local evidence: Local TF-IDF retrieval and the Aureva retail knowledge graph "
            "did not find relevant policy documents or retail entities matching your question.\n\n"
            "Try asking about promotion margin floors, stockout guardrails, Diwali/Sankranti/Christmas seasonal demand, "
            "customer segments (Loyal, Premium, Price-Sensitive), or select a specific Focus SKU, City, and Segment above."
        )
        log_audit(
            db=db,
            actor_username=user.username,
            actor_role=user.role,
            action="ASSISTANT_QUERY",
            entity_type="assistant",
            entity_id="rag",
            details={"query": guard.sanitized_query[:120], "chunks_returned": 0, "insufficient_evidence": True},
        )
        return {
            "blocked": False,
            "insufficient_evidence": True,
            "guardrail_rule": None,
            "answer": insufficient_msg,
            "citations": [],
            "graph_facts": [],
            "graph_meta": graph_ctx["meta"],
            "live_context": {},
        }

    # 5. Live operational DB state
    overview = get_dashboard_overview(db)
    kpis = overview["kpis"]
    live_context: dict = {
        "low_stock_skus": kpis["low_stock_skus"],
        "excess_stock_skus": kpis["excess_stock_skus"],
        "approved_campaigns": kpis["approved_campaigns"],
        "pending_campaigns": kpis["pending_campaigns"],
        "projected_approved_incremental_profit_synthetic": kpis["projected_approved_incremental_profit_synthetic"],
    }
    if opt_summary:
        live_context["focused_optimization"] = opt_summary

    # Build complete, unclipped grounded answer
    lines = []
    if opt_summary:
        lines.append(
            f"**Focused Promotion Evaluation ({opt_summary['product']} | {opt_summary['city']} | {opt_summary['segment']}):** "
            f"{opt_summary['rationale_summary']} (Sellable budget: {opt_summary['sellable_budget']} units)."
        )

    if chunks:
        for idx, chunk in enumerate(chunks[:3]):
            if idx == 0 or chunk["similarity_score"] >= 0.09:
                lines.append(
                    f"**Policy & Playbook Evidence ({chunk['doc_title']} — {chunk['section_heading']}):**\n"
                    f"{chunk['text']}"
                )
    else:
        lines.append(
            "**Policy Corpus Coverage:** No policy section met the TF-IDF similarity threshold for this exact wording; "
            "answering from live operational telemetry and retail knowledge graph context."
        )

    if graph_ctx["facts"]:
        lines.append(
            "**Relevant Knowledge Graph Relationships:**\n• " + "\n• ".join(graph_ctx["facts"][:6])
        )

    lines.append(
        f"**Live Operational State:** {kpis['approved_campaigns']} approved campaigns "
        f"(projected synthetic incremental profit: INR {kpis['projected_approved_incremental_profit_synthetic']:,.2f}), "
        f"{kpis['pending_campaigns']} pending approval, {kpis['excess_stock_skus']} excess-stock SKU-regions ready for clearance, "
        f"and {kpis['low_stock_skus']} low-stock SKU-regions protected against stockout."
    )

    lines.append(
        "_Note: Response synthesized locally using TF-IDF document retrieval, NetworkX knowledge graph traversal, "
        "and live SQLite/RandomForest computations (no external commercial LLM). Campaign profit projections are synthetic ML forecasts._"
    )

    log_audit(
        db=db,
        actor_username=user.username,
        actor_role=user.role,
        action="ASSISTANT_QUERY",
        entity_type="assistant",
        entity_id="rag",
        details={"query": guard.sanitized_query[:120], "chunks_returned": len(chunks), "graph_facts": len(graph_ctx["facts"])},
    )

    return {
        "blocked": False,
        "insufficient_evidence": False,
        "guardrail_rule": None,
        "answer": "\n\n".join(lines),
        "citations": [
            {
                "doc_title": c["doc_title"],
                "doc_category": c["doc_category"],
                "section_heading": c["section_heading"],
                "chunk_strategy": c["chunk_strategy"],
                "similarity_score": c["similarity_score"],
                "excerpt": c["text"],
            }
            for c in chunks
        ],
        "graph_facts": graph_ctx["facts"],
        "graph_meta": graph_ctx["meta"],
        "live_context": live_context,
    }
