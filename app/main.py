"""FastAPI application entrypoint, lifecycle initialization, and static dashboard serving."""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import assistant, auth, campaigns, dashboard, intelligence, inventory, optimizer
from app.config import STATIC_DIR, settings
from app.database import SessionLocal, init_db
from app.knowledge.retriever import build_or_load_rag_index
from app.ml.predictor import load_model_artifact
from app.seed_data import bootstrap_initial_admin, seed_database_if_empty
from app.services.optimizer import seed_initial_recommendations


def initialize_system() -> None:
    """Idempotently initialize schema, initial admin bootstrap, synthetic dataset, ML model, and RAG."""
    init_db()
    db = SessionLocal()
    try:
        bootstrap_initial_admin(db)
        seed_database_if_empty(db)
        load_model_artifact(db=db)
        build_or_load_rag_index(db)
        seed_initial_recommendations(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_system()
    yield


app = FastAPI(
    title=settings.app_title,
    description=settings.app_tagline,
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API routers
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(intelligence.router)
app.include_router(optimizer.router)
app.include_router(campaigns.router)
app.include_router(inventory.router)
app.include_router(assistant.router)


@app.get("/api/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "app": settings.app_name,
        "tagline": settings.app_tagline,
        "environment": settings.environment,
    }


STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
@app.get("/admin-login", include_in_schema=False)
def serve_frontend():
    return FileResponse(STATIC_DIR / "index.html")
