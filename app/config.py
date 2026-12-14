"""Application configuration and policy defaults."""

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"


class Settings(BaseSettings):
    app_name: str = "Aureva"
    app_title: str = "Aureva — Intelligent Promotion and Inventory Alignment Platform"
    app_tagline: str = "Clarity for every retail decision."
    environment: str = "development"
    random_seed: int = 42

    database_url: str = f"sqlite:///{(DATA_DIR / 'promosync.db').as_posix()}"
    model_path: str = (DATA_DIR / "demand_rf_model.joblib").as_posix()
    rag_index_path: str = (DATA_DIR / "rag_tfidf.joblib").as_posix()

    # Session & security settings
    session_ttl_hours: int = 24
    secret_key: str = "promosync-local-dev-hmac-key-change-in-prod-2026"
    allow_dev_reset: bool = True
    enable_demo_login: bool = False

    # Brute-force protection settings
    max_failed_login_attempts: int = 5
    login_lockout_minutes: int = 15
    ip_login_max_attempts: int = 20
    ip_login_window_seconds: int = 300

    # Initial Admin Bootstrap (read from PROMOSYNC_INITIAL_ADMIN_* env vars; never hardcoded)
    initial_admin_username: str = "teams"
    initial_admin_password: str | None = None
    initial_admin_email: str = "teams@promosync.local"

    # Optional role account seeding passwords via env vars (development setup only)
    demo_marketing_password: str | None = None
    demo_inventory_password: str | None = None
    demo_approver_password: str | None = None
    demo_analyst_password: str | None = None

    @property
    def is_demo_mode_active(self) -> bool:
        return self.environment.strip().lower() == "development" and self.enable_demo_login

    # Business Guardrail Defaults
    min_gross_margin_pct: float = 12.0
    max_standard_discount_pct: float = 40.0
    max_clearance_discount_pct: float = 50.0
    default_marketing_fixed_cost: float = 2500.0
    default_marketing_unit_cost: float = 12.0
    campaign_horizon_days: int = 7

    # Optional Neo4j integration (gracefully falls back to NetworkX when unset)
    neo4j_uri: str | None = None
    neo4j_user: str | None = None
    neo4j_password: str | None = None

    model_config = SettingsConfigDict(env_prefix="PROMOSYNC_", env_file=".env", extra="ignore")


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)
