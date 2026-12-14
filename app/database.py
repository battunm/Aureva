"""Database engine, session management, and SQLite foreign-key enforcement."""

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings


def _build_engine(db_url: str):
    connect_args = {}
    if db_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}
    eng = create_engine(db_url, connect_args=connect_args, future=True)

    if db_url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.close()

    return eng


engine = _build_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
Base = declarative_base()


def get_db():
    """FastAPI dependency yielding a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Create all relational tables if they do not exist and apply idempotent column migrations."""
    import app.models  # noqa: F401
    Base.metadata.create_all(bind=engine)

    if settings.database_url.startswith("sqlite"):
        with engine.begin() as conn:
            cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()}
            migrations = [
                ("email", "ALTER TABLE users ADD COLUMN email VARCHAR(160)"),
                ("requested_role", "ALTER TABLE users ADD COLUMN requested_role VARCHAR(40)"),
                ("must_change_password", "ALTER TABLE users ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0"),
                ("failed_login_attempts", "ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER NOT NULL DEFAULT 0"),
                ("locked_until", "ALTER TABLE users ADD COLUMN locked_until DATETIME"),
                ("password_changed_at", "ALTER TABLE users ADD COLUMN password_changed_at DATETIME"),
            ]
            for col_name, ddl in migrations:
                if col_name not in cols:
                    conn.execute(text(ddl))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)"))
            conn.execute(
                text(
                    "UPDATE users SET email = LOWER(username) || '@promosync.local' "
                    "WHERE email IS NULL OR TRIM(email) = ''"
                )
            )
