"""Pytest fixtures providing an isolated database, trained ML model, and FastAPI TestClient."""

import os
from pathlib import Path
import tempfile
import pytest
from fastapi.testclient import TestClient


# Configure isolated test paths & test-only bootstrap env vars BEFORE importing app modules
_TEST_TMP = Path(tempfile.mkdtemp(prefix="promosync_test_"))
os.environ["PROMOSYNC_DATABASE_URL"] = f"sqlite:///{(_TEST_TMP / 'test_promosync.db').as_posix()}"
os.environ["PROMOSYNC_MODEL_PATH"] = (_TEST_TMP / "test_rf.joblib").as_posix()
os.environ["PROMOSYNC_RAG_INDEX_PATH"] = (_TEST_TMP / "test_rag.joblib").as_posix()
os.environ["PROMOSYNC_ENVIRONMENT"] = "development"
os.environ["PROMOSYNC_ENABLE_DEMO_LOGIN"] = "false"
os.environ["PROMOSYNC_INITIAL_ADMIN_USERNAME"] = "teams"
os.environ["PROMOSYNC_INITIAL_ADMIN_PASSWORD"] = "TestInitAdmin!2026"
os.environ["PROMOSYNC_DEMO_MARKETING_PASSWORD"] = "Market@Promo2026"
os.environ["PROMOSYNC_DEMO_INVENTORY_PASSWORD"] = "Stock@Promo2026"
os.environ["PROMOSYNC_DEMO_APPROVER_PASSWORD"] = "Approve@Promo2026"
os.environ["PROMOSYNC_DEMO_ANALYST_PASSWORD"] = "Analyst@Promo2026"

from app.main import app, initialize_system  # noqa: E402
from app.database import SessionLocal  # noqa: E402


TEST_ADMIN_INITIAL_PW = os.environ["PROMOSYNC_INITIAL_ADMIN_PASSWORD"]
TEST_ADMIN_CHANGED_PW = "TeamsAdmin!Rotated2026"


@pytest.fixture(scope="session", autouse=True)
def setup_test_environment():
    initialize_system()
    yield


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as tc:
        yield tc


def auth_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
