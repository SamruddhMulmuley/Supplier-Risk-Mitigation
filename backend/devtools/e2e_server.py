"""DEV/TEST ONLY: the API for the Playwright end-to-end tests.

Uses its own database (``sre2e`` on the embedded PostgreSQL, or E2E_DATABASE_URL), wipes and
reseeds it on every start, fixes "today" to 2026-12-05 and shrinks the upload limit so the
size checks can be tested with small files. Never point it at a real database.

    .venv/bin/python -m devtools.e2e_server            (port 8100; Playwright starts it itself)
"""
from __future__ import annotations

import os

os.environ.setdefault("DEMO_TODAY", "2026-12-05")
os.environ.setdefault("MAX_UPLOAD_MB", "0.05")  # 50 KB
os.environ["AUTH_MODE"] = "demo"
# reminders written during the tests go to a throwaway folder, never the real outbox
import tempfile  # noqa: E402
os.environ.setdefault("CHASE_OUTBOX", tempfile.mkdtemp(prefix="sre2e-outbox-"))
# ERP connections: the stand-in ERP database and the import folder also go to throwaway folders
_erp = tempfile.mkdtemp(prefix="sre2e-erp-")
os.environ.setdefault("IMPORT_ROOT", os.path.join(_erp, "inbox"))
os.environ.setdefault("ERP_DEMO_FILE", os.path.join(_erp, "erp.sqlite"))


def database_url() -> str:
    url = os.environ.get("E2E_DATABASE_URL")
    if url:
        return url
    import pgserver
    from pathlib import Path
    data_dir = Path(os.environ.get("PGSERVER_DIR", Path.home() / ".supplier-risk" / "pgdata"))
    import psycopg
    srv = pgserver.get_server(str(data_dir), cleanup_mode=None)
    # pgserver's psql() helper runs through a shell and breaks on paths with spaces: use psycopg.
    with psycopg.connect(srv.get_uri(), autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = 'sre2e'").fetchone():
            c.execute("CREATE DATABASE sre2e")
    return srv.get_uri("sre2e")


def main():
    os.environ["DATABASE_URL"] = database_url()
    from app import db as dbmod, seed
    eng = dbmod.init_engine()
    seed.reset(eng)
    with dbmod.SessionLocal() as s:
        seed.seed(s, write_samples=False)
        seed._seed_integrations(s, seed.today())  # the two demo ERP connections, in the folders above
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("E2E_API_PORT", "8100")), log_level="warning")


if __name__ == "__main__":
    main()
