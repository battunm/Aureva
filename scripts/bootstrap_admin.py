"""One-time first-run CLI script to create the initial admin account securely."""

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.models import User  # noqa: E402
from app.seed_data import bootstrap_initial_admin  # noqa: E402


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.role == "admin").first()
        if existing is not None:
            print(f"An admin account ('{existing.username}') already exists. Skipping bootstrap.")
            return

        username = os.environ.get("PROMOSYNC_INITIAL_ADMIN_USERNAME", settings.initial_admin_username).strip().lower()
        password = os.environ.get("PROMOSYNC_INITIAL_ADMIN_PASSWORD") or settings.initial_admin_password
        if not password:
            password = getpass.getpass(f"Enter initial password for admin '{username}': ")
            confirm = getpass.getpass("Confirm initial password: ")
            if password != confirm:
                print("Error: Passwords do not match.")
                sys.exit(1)

        if len(password) < 8:
            print("Error: Initial password must be at least 8 characters.")
            sys.exit(1)

        settings.initial_admin_username = username
        settings.initial_admin_password = password
        created = bootstrap_initial_admin(db)
        if created:
            print(f"Initial admin '{created.username}' created successfully (password change required on first login).")
        else:
            print("Admin bootstrap skipped.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
