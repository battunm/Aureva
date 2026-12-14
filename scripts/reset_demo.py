"""Explicit developer-only script to wipe operational edits and reset demo data."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import SessionLocal, init_db  # noqa: E402
from app.knowledge.retriever import build_or_load_rag_index, clear_rag_cache  # noqa: E402
from app.ml.predictor import clear_model_cache  # noqa: E402
from app.ml.trainer import train_and_persist_model  # noqa: E402
from app.seed_data import reset_demo_data  # noqa: E402
from app.services.optimizer import seed_initial_recommendations  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Developer-only reset for Aureva demo database.")
    parser.add_argument("--confirm", action="store_true", help="Required flag to confirm resetting database.")
    args = parser.parse_args()
    if not args.confirm:
        print("Aborted: pass --confirm to explicitly reset demo data.")
        sys.exit(1)

    init_db()
    clear_model_cache()
    clear_rag_cache()
    db = SessionLocal()
    try:
        reset_demo_data(db, actor_username="dev_cli", reason="Explicit CLI developer reset")
        train_and_persist_model(db, force_retrain=True)
        build_or_load_rag_index(db, force_rebuild=True)
        seed_initial_recommendations(db)
        print("Aureva demo data reset and retrained successfully.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
