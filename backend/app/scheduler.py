"""Run the scheduled imports that are due now (Batch 12), then refresh the exceptions queue.

    cd backend && .venv/bin/python -m app.scheduler          (or: make imports)

Call it every 15 minutes from cron, launchd or Task Scheduler. Each connection runs once a day, at
or after its time; calling more often never runs one twice. Alternatively set RUN_SCHEDULER=1 and
the API server checks every minute by itself.
"""
from __future__ import annotations

from . import integrations as IG, migrate
from .db import SessionLocal, init_engine
from .models import DataConnection


def main() -> int:
    eng = init_engine()
    migrate.upgrade(eng)
    with SessionLocal() as db:
        runs = IG.run_due(db)
        for r in runs:
            name = db.get(DataConnection, r.connection_id).name
            print(f"{name:40s} {r.status:10s} {r.message}")
        if not runs:
            print("Nothing due.")
        return 1 if any(r.status == "failed" for r in runs) else 0


if __name__ == "__main__":
    raise SystemExit(main())
