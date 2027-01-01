"""Shared bootstrap for repo-root scripts: put backend/ on sys.path and
open a database session against DATABASE_URL (SQLite by default)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from app.catalog import seed_catalog  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402


def open_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    seed_catalog(db)
    return db


def database_kind():
    from app.config import settings
    return "postgresql" if settings.database_url.startswith("postgres") else "sqlite"
