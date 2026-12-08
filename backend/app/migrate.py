"""Schema management through Alembic (backend/migrations). The app never calls
create_all: every schema change is a migration file, applied with `upgrade head`.

Databases created before migrations existed (by create_all) have tables but no
alembic_version row; they are stamped at the baseline (0001) and then upgraded.
"""
from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from .db import BACKEND_DIR, Base


def _config(conn) -> Config:
    cfg = Config(str(Path(BACKEND_DIR) / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(BACKEND_DIR) / "migrations"))
    cfg.attributes["connection"] = conn
    return cfg


def upgrade(engine) -> None:
    with engine.begin() as conn:
        cfg = _config(conn)
        names = set(inspect(conn).get_table_names())
        if "alembic_version" not in names and "users" in names:
            command.stamp(cfg, "0001")  # pre-migration database
        command.upgrade(cfg, "head")


def drop_everything(engine) -> None:
    """Demo/test only: remove every app table, the migration marker and triggers."""
    with engine.begin() as conn:
        Base.metadata.drop_all(conn)
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        if conn.dialect.name == "postgresql":
            conn.execute(text("DROP FUNCTION IF EXISTS audit_log_append_only() CASCADE"))
