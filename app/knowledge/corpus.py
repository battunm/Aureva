"""Enterprise retail policy and playbook knowledge corpus for RAG."""

RETAIL_KNOWLEDGE_DOCUMENTS = [
    {
        "doc_key": "policy-promotion-guardrails",
        "title": "PromoSync AI Promotion & Margin Guardrail Policy",
        "category": "Governance & Margin Policy",
        "content": """## Minimum Gross Margin Protection
All promotional campaigns must preserve a minimum gross margin floor of 12% across standard retail categories (with tighter product-specific floors such as 18% for Accessories, 20% for Fashion, and 22% for Personal Care; Smartphones carry an 8% structural floor). Discounted selling price must strictly exceed unit cost. Any candidate discount violating the category or SKU margin floor is rejected automatically unless an explicit Excess Stock Clearance override reduces the floor to 5% on overstocked SKUs.

## Discount Ceiling and Brand Equity Rules
Standard promotional discounts are capped at 40%. Excess-stock clearance mode permits up to 50% discount only when inventory status is EXCESS_STOCK. For Premium customers, discounts above 25% are prohibited under normal stock conditions to prevent brand equity erosion and anchor-price degradation.

## Inventory & Stockout Prevention Guardrails
Promotions must never be approved on LOW_STOCK items (physical stock at or below reorder point). Sellable inventory budget is calculated as: Physical Stock minus Existing Campaign Reservations minus Safety Stock minus Expected 7-Day Non-Target Segment Demand. If expected promotional demand exceeds the sellable budget by more than 25%, or if sellable budget is zero, the optimizer refuses the discount and returns NO PROMOTION RECOMMENDED.

## Campaign Overlap & Reservation Locking
Only one APPROVED campaign is permitted per (Product, Region) pair within overlapping planning dates. Approving a campaign atomically reserves forecasted units using optimistic inventory version locking. Rejecting or cancelling an approved campaign immediately releases reserved inventory back to the sellable pool.""",
    },
    {
        "doc_key": "playbook-indian-seasonal-demand",
        "title": "Indian Regional & Seasonal Demand Playbook",
        "category": "Demand Intelligence",
        "content": """## Festive Demand Cycles (Diwali, Sankranti, Christmas)
Diwali delivers the strongest seasonal demand uplift (1.48x baseline multiplier), particularly across Electronics, Smartphones, Fashion, and Home Appliances in Delhi NCR, Mumbai, and Bengaluru. Sankranti (1.28x multiplier) drives strong regional surges in Hyderabad, Vijayawada, and Chennai for Fashion, Grocery staples, and Home Appliances. Christmas and year-end retail (1.25x multiplier) elevates gifting in Accessories, Personal Care, and Footwear.

## Summer Sale & Regular Baseline Periods
Summer Sale (1.22x multiplier) concentrates demand in cooling Home Appliances (BLDC fans, air fryers), Summer Fashion, and Hydration/Sports gear. During Regular periods (1.00x multiplier), broad deep discounting rarely produces positive incremental profit after marketing costs; targeted 5%-15% offers on high-affinity segments outperform blanket markdowns.

## Regional Demand Nuances
Mumbai (1.28x base index), Bengaluru (1.24x), and Delhi NCR (1.22x) exhibit higher baseline velocity and stronger premium smartphone/electronics absorption. Vijayawada (0.94x) and Chennai (1.05x) show higher price elasticity in Grocery, Footwear, and Value Fashion, favoring moderate 15%-25% targeted offers when stock is healthy or excess.""",
    },
    {
        "doc_key": "guide-customer-segmentation-rfm",
        "title": "Customer Segmentation & Personalization Strategy Guide",
        "category": "Customer Intelligence",
        "content": """## Price-Sensitive and Frequent Shoppers
Price-sensitive customers (discount sensitivity ~0.92) respond strongly to 20%-35% promotions in Fashion, Footwear, Grocery, and Accessories. Frequent shoppers (high order cadence, sensitivity ~0.58) convert efficiently on shallow 5%-15% basket-builder incentives, provided inventory comfortably covers non-target baseline demand.

## Loyal and Premium Segments
Loyal customers exhibit high repeat purchase frequency and strong category affinity across Electronics, Home Appliances, and Personal Care. Offer 10%-20% targeted loyalty perks or cross-sell bundles (e.g., GaN chargers with smartphones) instead of deep markdowns. Premium customers (high average order value, sensitivity ~0.22) show low incremental lift from deep discounts; prioritize availability, flagship launches, and cap discounts at 15%-25%.

## New and Inactive Win-Back Segments
New customers respond well to 10%-20% onboarding offers on Personal Care and Accessories to stimulate a second order. Inactive customers (>60 days recency) require 20%-30% win-back triggers, which should only be deployed on high-margin EXCESS_STOCK items where incremental profit outweighs fixed marketing spend.""",
    },
    {
        "doc_key": "sop-ml-forecasting-and-explainability",
        "title": "Demand Forecasting & Optimization Methodology SOP",
        "category": "AI Governance & ML",
        "content": """## Random Forest Demand Model & Leakage Prevention
PromoSync AI forecasts 7-day campaign unit demand using a Scikit-learn RandomForestRegressor trained on chronological splits (earliest 70% training, middle 15% validation, latest 15% held-out test). All features—prior 7-day and 28-day sales, regional demand index, seasonal multiplier, product affinity, and segment sensitivity—are strictly pre-campaign inputs. Realized post-campaign sales are never included as predictors.

## Conservative Demand & Synthetic Forecast Distinction
To mitigate overstocking or optimistic revenue projections, the optimizer reports both expected demand and a conservative demand estimate derived by subtracting the validation 80th-percentile over-prediction residual. This conservative bound is an empirical heuristic rather than a calibrated probability interval. All campaign projections are explicitly tagged as synthetic ML forecasts until real-world post-campaign units are recorded.

## Global Feature Importance vs Local Explanations
Global Random Forest feature importances describe aggregate variance reduction across all historical campaigns and are not causal proofs for an individual recommendation. Individual campaign explainability is computed directly from the SKU's sellable inventory budget breakdown, margin math across 0%-50% discount tiers, and explicit guardrail pass/fail checks.""",
    },
]
