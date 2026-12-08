"""Database setup.

DATABASE_URL selects the database. When it is not set the app starts a local,
embedded PostgreSQL 16 (the ``pgserver`` package) with its data directory in
``PGSERVER_DIR`` (default ``~/.supplier-risk/pgdata``; PostgreSQL's socket path
cannot contain spaces) -- no system install needed. Tests use SQLite in memory
unless TEST_DATABASE_URL is set.
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
_pg_server = None


class Base(DeclarativeBase):
    pass


def resolve_database_url() -> str:
    global _pg_server
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    import pgserver  # embedded PostgreSQL for local pilot

    data_dir = Path(os.environ.get("PGSERVER_DIR", Path.home() / ".supplier-risk" / "pgdata"))
    if " " in str(data_dir):
        raise RuntimeError(f"PGSERVER_DIR must not contain spaces: {data_dir}")
    data_dir.parent.mkdir(parents=True, exist_ok=True)
    _pg_server = pgserver.get_server(str(data_dir), cleanup_mode=None)
    uri = _pg_server.get_uri()  # postgresql://postgres:@/postgres?host=...
    return uri.replace("postgresql://", "postgresql+psycopg://", 1)


def make_engine(url: str):
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    kwargs = {"future": True}
    if url.startswith("sqlite"):
        from sqlalchemy.pool import StaticPool
        kwargs.update(connect_args={"check_same_thread": False}, poolclass=StaticPool)
    return create_engine(url, **kwargs)


engine = None
SessionLocal = sessionmaker(autoflush=False, expire_on_commit=False)


def init_engine(url: str | None = None):
    global engine
    engine = make_engine(url or resolve_database_url())
    SessionLocal.configure(bind=engine)
    return engine


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
