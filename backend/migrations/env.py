"""Alembic environment. Run from backend/:  .venv/bin/alembic upgrade head
The app also runs `upgrade head` itself at startup (app/migrate.py), passing its
own connection in config.attributes["connection"]."""
from alembic import context

from app import models  # noqa: F401  (registers tables on Base.metadata)
from app.db import Base, make_engine, resolve_database_url

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    conn = config.attributes.get("connection")
    if conn is not None:
        _run(conn)
        return
    engine = make_engine(resolve_database_url())
    with engine.begin() as c:
        _run(c)


def _run(conn) -> None:
    context.configure(connection=conn, target_metadata=target_metadata,
                      render_as_batch=conn.dialect.name == "sqlite", compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) mode is not supported; run against a database.")
run_migrations_online()
