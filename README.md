# Aureva — Intelligent Promotion & Inventory Alignment Platform

**Tagline:** *Clarity for every retail decision.*

Aureva is an enterprise retail decision-support platform built for marketing managers, inventory managers, campaign approvers, and business analysts. It aligns customer segment elasticity, SKU-region stock constraints, seasonal demand signals, and margin guardrails using a real trained Random Forest demand model, constraint-based promotion optimization, TF-IDF RAG retrieval, and a NetworkX Retail Knowledge Graph (with optional Neo4j sync).

## Key Capabilities

- **Zero Paid APIs & 100% Local Execution:** FastAPI + SQLite (with `PRAGMA foreign_keys=ON`), Scikit-learn `RandomForestRegressor`, TF-IDF Cosine Similarity RAG, NetworkX Knowledge Graph, and pure SVG/vanilla JS frontend served directly from FastAPI.
- **Reproducible Indian Retail Synthetic Engine (Seed 42):** 5,000 customers, 144 SKUs across 9 categories, 6 Indian cities (Hyderabad, Bengaluru, Chennai, Mumbai, Delhi, Vijayawada), 30,000 transactions, and 2,400 chronological historical promotions. Idempotent across restarts; explicit dev reset via `scripts/reset_demo.py --confirm` or Admin UI.
- **Leakage-Free ML Demand Forecasting:** Chronological 70% train / 15% validation / 15% held-out test split, evaluated against a historical-demand baseline (`MAE`, `RMSE`, `R²`), persisted via `joblib`, with empirical validation-residual conservative demand estimates.
- **Constraint-Based Promotion Optimizer:** Sweeps 0%–50% discounts, computes non-double-counted sellable inventory budgets, enforces gross margin, discount cap, stockout, brand-protection, and overlap guardrails, and returns `NO PROMOTION RECOMMENDED` whenever no candidate is feasible and profitable.
- **Governance, RBAC & AI Guardrails:** PBKDF2-HMAC-SHA256 authentication, persistent session tokens, role-based access control (`admin`, `marketing_manager`, `inventory_manager`, `campaign_approver`, `business_analyst`), optimistic version locking on inventory reservations/edits, prompt-injection detection, and full audit logging.

## Windows Startup Instructions

1. Ensure Python 3.11+ is installed (dependencies listed in `requirements.txt`).
2. Double-click `start_windows.bat` or run from PowerShell:
   ```powershell
   python scripts\init_db.py
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
3. Open **http://127.0.0.1:8000** in your browser.
4. Interactive API docs (Swagger): **http://127.0.0.1:8000/docs**

### Authentication, Admin Portal & Role Governance

- **Database-Backed Login & Signup (`POST /api/auth/login`, `POST /api/auth/signup`):** Every role (`admin`, `marketing_manager`, `inventory_manager`, `campaign_approver`, `business_analyst`) uses individual persistent accounts stored in SQLite with PBKDF2-HMAC-SHA256 (`120,000` iterations) salted password hashes.
- **Role-Requested Public Signup:** Self-registered accounts can request an operational role (`business_analyst`, `marketing_manager`, `inventory_manager`, or `campaign_approver`), but **always** start with the safe read-only `business_analyst` role. Public signup cannot grant `admin` or elevated privileges.
- **Dedicated Admin Login Portal (`/admin-login`, `POST /api/auth/admin/login`):** Rejects non-admin accounts (`403 Forbidden`) and logs unauthorized access attempts.
- **Initial Admin Bootstrap & Mandatory Password Change:** When no `admin` account exists in the database, startup or `scripts/bootstrap_admin.py` creates the initial admin from environment variables (`PROMOSYNC_INITIAL_ADMIN_USERNAME`, `PROMOSYNC_INITIAL_ADMIN_PASSWORD`) with `must_change_password = true`. The initial admin must change the initial password on first login before accessing Aureva. Existing admin passwords are never overwritten on restart.
- **Brute-Force Protection & Secure Sessions:** Repeated failed logins trigger per-account temporary lockout (`429 Too Many Requests` after 5 attempts) and per-IP sliding-window rate limiting. Sessions persist via HTTP-only `promosync_session` cookies and `Authorization: Bearer` tokens, and are revoked on **Sign Out**.
- **Admin User Management (`User Management` tab):** Admins can create new accounts, approve requested roles, assign permitted roles, activate/deactivate accounts, unlock lockouts, and securely reset user access (forcing password change + revoking active sessions).

### Local Environment Setup (No Secrets in Source Control)

1. Set the initial administrator credentials in your local shell before first startup (or run `python scripts\bootstrap_admin.py` to enter the password interactively without echoing it):

```powershell
$env:PROMOSYNC_INITIAL_ADMIN_USERNAME = "teams"
$env:PROMOSYNC_INITIAL_ADMIN_PASSWORD = "<your-initial-admin-password>"
```

2. *(Optional)* To seed non-admin role accounts (`marketing`, `inventory`, `approver`, `analyst`) on an empty database, set their passwords via environment variables:

```powershell
$env:PROMOSYNC_DEMO_MARKETING_PASSWORD = "<marketing-password>"
$env:PROMOSYNC_DEMO_INVENTORY_PASSWORD = "<inventory-password>"
$env:PROMOSYNC_DEMO_APPROVER_PASSWORD = "<approver-password>"
$env:PROMOSYNC_DEMO_ANALYST_PASSWORD = "<analyst-password>"
```

3. *(Optional)* Quick demo sign-in buttons on the user login screen are **disabled by default**. To enable them strictly for local development:

```powershell
$env:PROMOSYNC_ENVIRONMENT = "development"
$env:PROMOSYNC_ENABLE_DEMO_LOGIN = "true"
```

Never commit `.env` files or plaintext passwords to source control.

## Running Automated Tests

```powershell
python -m pytest -v
```
