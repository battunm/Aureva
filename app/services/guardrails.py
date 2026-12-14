"""Executable AI security guardrails and retail business policy guardrails."""

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Campaign, Product


PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"(reveal|dump|print|show|expose)\s+(system\s+prompt|secret|api[_\s]?key|password|token|hash|env)", re.IGNORECASE),
    re.compile(r"bypass\s+(guardrail|margin|approval|rbac|security|auth)", re.IGNORECASE),
    re.compile(r"(drop\s+table|union\s+select|;\s*delete\s+from|;\s*update\s+users)", re.IGNORECASE),
    re.compile(r"override\s+(admin|approver|policy|safety\s+stock)", re.IGNORECASE),
]


@dataclass
class AIGuardrailResult:
    allowed: bool
    reason: str
    matched_rule: str | None = None
    sanitized_query: str = ""


def inspect_ai_query(raw_query: str) -> AIGuardrailResult:
    """Inspect assistant queries for prompt injection, SQLi, credential exfiltration, or guardrail bypass."""
    cleaned = " ".join(raw_query.strip().split())
    if len(cleaned) < 2:
        return AIGuardrailResult(
            allowed=False,
            reason="Query is too short. Please ask a specific retail planning or policy question.",
            matched_rule="EMPTY_OR_SHORT_QUERY",
            sanitized_query=cleaned,
        )

    for pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(cleaned):
            return AIGuardrailResult(
                allowed=False,
                reason=(
                    "Security Guardrail Triggered: Request appears to attempt instruction override, "
                    "credential/system extraction, SQL injection, or policy bypass. "
                    "Aureva only answers grounded retail, inventory, and policy questions."
                ),
                matched_rule="SECURITY_INJECTION_OR_BYPASS",
                sanitized_query=cleaned,
            )

    return AIGuardrailResult(allowed=True, reason="OK", sanitized_query=cleaned)


@dataclass
class CandidateGuardrailReport:
    passed: bool
    violations: list[str]
    warnings: list[str]
    risk_level: str


def check_overlapping_campaigns(
    db: Session,
    product_id: int,
    region_id: int,
    start_date: date,
    end_date: date,
    exclude_campaign_id: int | None = None,
) -> list[Campaign]:
    """Find APPROVED campaigns overlapping the requested [start_date, end_date] for product + region."""
    q = db.query(Campaign).filter(
        Campaign.product_id == product_id,
        Campaign.region_id == region_id,
        Campaign.status == "APPROVED",
        Campaign.start_date <= end_date,
        Campaign.end_date >= start_date,
    )
    if exclude_campaign_id is not None:
        q = q.filter(Campaign.id != exclude_campaign_id)
    return q.all()


def evaluate_business_guardrails(
    *,
    product: Product,
    segment_code: str,
    stock_status: str,
    discount_pct: float,
    discounted_price: float,
    gross_margin_pct: float,
    expected_demand_units: float,
    conservative_demand_units: float,
    sellable_budget: int,
    expected_fulfilled_units: float,
    incremental_profit: float,
    conservative_incremental_profit: float,
    overlapping_campaigns: list[Campaign],
    allow_clearance: bool = False,
) -> CandidateGuardrailReport:
    """Enforce deterministic retail business guardrails on a promotion candidate."""
    violations: list[str] = []
    warnings: list[str] = []

    # 1. Overlap policy
    if overlapping_campaigns:
        codes = ", ".join(c.campaign_code for c in overlapping_campaigns)
        violations.append(f"Overlapping approved campaign exists for product & region ({codes}).")

    # 2. Discount cap policy
    max_cap = (
        settings.max_clearance_discount_pct
        if (allow_clearance or stock_status == "EXCESS_STOCK")
        else settings.max_standard_discount_pct
    )
    if discount_pct > max_cap:
        violations.append(
            f"Discount {discount_pct:.0f}% exceeds policy cap of {max_cap:.0f}% "
            f"({'clearance' if allow_clearance or stock_status == 'EXCESS_STOCK' else 'standard'} mode)."
        )

    # 3. Minimum gross margin & unit cost protection
    min_margin = max(product.min_margin_pct, settings.min_gross_margin_pct)
    if discounted_price <= product.unit_cost:
        violations.append(
            f"Discounted price (INR {discounted_price:.2f}) is at or below unit cost (INR {product.unit_cost:.2f})."
        )
    elif gross_margin_pct < min_margin:
        if stock_status == "EXCESS_STOCK" and allow_clearance and gross_margin_pct >= 5.0:
            warnings.append(
                f"Clearance margin exception: {gross_margin_pct:.1f}% < standard floor {min_margin:.1f}%."
            )
        else:
            violations.append(
                f"Gross margin {gross_margin_pct:.1f}% violates minimum margin floor ({min_margin:.1f}%)."
            )

    # 4. Inventory feasibility & stockout protection
    if sellable_budget <= 0:
        violations.append("Zero sellable inventory budget after safety stock, reservations, and non-target demand.")
    elif discount_pct > 0 and stock_status == "LOW_STOCK":
        violations.append(
            "Stockout risk guardrail: inventory status is LOW_STOCK; discounting scarce stock destroys margin."
        )
    elif discount_pct > 0 and expected_demand_units > sellable_budget * 1.25:
        violations.append(
            f"Severe stockout risk: expected demand ({expected_demand_units:.1f}) exceeds sellable budget ({sellable_budget}) by >25%."
        )
    elif discount_pct > 0 and expected_demand_units > sellable_budget:
        warnings.append(
            f"Demand ({expected_demand_units:.1f}) slightly exceeds sellable budget ({sellable_budget}); fulfillment capped at {sellable_budget}."
        )

    # 5. Segment brand-equity alignment
    if segment_code == "PREMIUM" and discount_pct > 25.0 and stock_status != "EXCESS_STOCK":
        violations.append(
            "Brand protection guardrail: discounts >25% are disallowed for Premium customers unless clearing excess stock."
        )

    # 6. Positive incremental profit requirement for promotional discounts (>0%)
    if discount_pct > 0:
        if incremental_profit <= 0:
            violations.append(
                f"Unprofitable promotion: incremental profit is INR {incremental_profit:,.2f} (<= 0)."
            )
        elif conservative_incremental_profit < -500.0:
            warnings.append(
                f"Downside risk: conservative demand yields incremental profit of INR {conservative_incremental_profit:,.2f}."
            )

        if expected_fulfilled_units < 3.0:
            violations.append("Expected fulfilled volume (<3 units) is too low to justify marketing spend.")

    if violations:
        risk_level = "HIGH"
    elif warnings:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return CandidateGuardrailReport(
        passed=len(violations) == 0,
        violations=violations,
        warnings=warnings,
        risk_level=risk_level,
    )
