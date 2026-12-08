"""Morning summary: refresh the exceptions queue, then write one e-mail-ready HTML
digest per analyst/approver to backend/outbox/<date>/<username>.html.

    cd backend && .venv/bin/python -m app.digest        (or: make digest)

Schedule it before the shift starts (cron, launchd, Task Scheduler). Sending is left
to your mail relay: the files are complete HTML e-mails with no external assets.
Set APP_URL so the links point at your deployment (default http://localhost:5173).
"""
from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import select

from . import migrate, queue
from .db import BACKEND_DIR, SessionLocal, init_engine
from .models import User
from .services import today

OUTBOX = Path(os.environ.get("DIGEST_OUTBOX", Path(BACKEND_DIR) / "outbox"))


def run() -> list[tuple[str, Path, dict]]:
    eng = init_engine()
    migrate.upgrade(eng)
    app_url = os.environ.get("APP_URL", "http://localhost:5173")
    out = []
    with SessionLocal() as db:
        queue.refresh(db, "morning_digest")
        folder = OUTBOX / today().isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        for u in db.scalars(select(User).where(User.role.in_(("analyst", "approver"))).order_by(User.username)):
            d = queue.digest(db, u)
            path = folder / f"{u.username}.html"
            path.write_text(queue.digest_html(d, app_url))
            out.append((u.username, path, d["counts"]))
    return out


if __name__ == "__main__":
    for username, path, c in run():
        print(f"{username:16s} new {c['new']:>2}  worse {c['worsened']:>2}  mine {c['mine']:>2}  "
              f"overdue {c['overdue']:>2}  decisions {c['decisions']:>2}  -> {path}")
