"""Standalone initialization script: creates schema, seeds data idempotently, trains ML & RAG."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import initialize_system  # noqa: E402


if __name__ == "__main__":
    print("Initializing Aureva database, synthetic data, ML model, and RAG index...")
    initialize_system()
    print("Aureva initialization complete.")
