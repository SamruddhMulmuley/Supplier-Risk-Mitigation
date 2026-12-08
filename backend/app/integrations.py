"""Data and integration (Batch 12).

Connections bring data in without anyone uploading a file:
* folder:   the newest file matching a pattern (CSV or Excel) in a folder under IMPORT_ROOT, the way
            most ERPs (SAP, Oracle, Dynamics) export on a schedule;
* database: a read-only SELECT against the ERP's database (or a reporting copy of it). The address is
            never stored: the connection names an environment variable ERP_<NAME> that holds it, so
            passwords stay in the server's environment.

Every run goes through the normal importer (same checks, same history, same audit) and is logged as
a ConnectionRun. A run whose data is identical to the last imported run is recorded as "no change".
Scheduled runs: one per connection per day at its time, by `python -m app.scheduler` (cron) or the
in-process scheduler (RUN_SCHEDULER=1). The exceptions queue refreshes once after the runs.

API keys give other systems read-only access to /api/v1 (see api_v1.py).
"""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import io
import logging
import os
import re
import secrets
import threading
import time as _time
from collections import defaultdict, deque
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from . import config, importer, services as S
from .db import BACKEND_DIR
from .models import ApiKey, ConnectionRun, DataConnection, ImportBatch, utcnow
from .text import plural

log = logging.getLogger("integrations")

KINDS = ("folder", "database")
ON_ERRORS = ("skip_rows", "stop")
ENV_NAME = re.compile(r"^ERP_[A-Z0-9_]{1,40}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PATTERN = re.compile(r"^[A-Za-z0-9_.*?\-\[\]]{1,80}$")
FILE_TYPES = (".csv", ".xlsx")
# the demo's stand-in ERP database (ERP_DEMO_FILE moves it, e.g. for the end-to-end tests)
DEMO_ERP = Path(os.environ.get("ERP_DEMO_FILE", Path(BACKEND_DIR) / "erp_demo" / "erp.sqlite"))
GOOD = ("ok", "partial")


class ConnectionError_(ValueError):
    """A problem reading the source (shown to the user as the run's message)."""


def import_root() -> Path:
    return Path(os.environ.get("IMPORT_ROOT", Path(BACKEND_DIR) / "inbox")).resolve()


# =========================================================================== checking a connection's settings

def check_config(kind: str, entity: str, cfg: dict, schedule_time: Optional[str], on_errors: str) -> dict:
    """The cleaned settings, or ValueError with a message for the form."""
    if entity not in importer.TEMPLATES:
        raise ValueError(f"Unknown data type {entity!r}.")
    if kind not in KINDS:
        raise ValueError("Kind must be folder or database.")
    if schedule_time is not None and not TIME.match(schedule_time):
        raise ValueError("Schedule time must look like 02:00 (24-hour clock).")
    if on_errors not in ON_ERRORS:
        raise ValueError("on_errors must be skip_rows or stop.")
    if kind == "folder":
        raw = str(cfg.get("folder", "")).strip()
        if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw):
            raise ValueError("Folder must be a path inside the import folder, like erp/po.")
        folder = raw.strip("/")
        pattern = str(cfg.get("pattern", "")).strip()
        if not folder or folder.startswith(("~", "\\")) or ".." in Path(folder).parts or Path(folder).is_absolute():
            raise ValueError("Folder must be a path inside the import folder, like erp/po.")
        if not PATTERN.match(pattern) or not pattern.lower().endswith(FILE_TYPES + ("*",)):
            raise ValueError("File pattern must be a file name with * or ?, ending in .csv or .xlsx (e.g. po_*.csv).")
        _folder_path(folder)  # inside the root
        return {"folder": folder, "pattern": pattern}
    url_env = str(cfg.get("url_env", "")).strip()
    query = str(cfg.get("query", "")).strip()
    if not ENV_NAME.match(url_env):
        raise ValueError("The database address must come from an environment variable named ERP_<NAME>, "
                         "e.g. ERP_SAP_URL. The address itself is never stored in the app.")
    check_query(query)
    return {"url_env": url_env, "query": query.rstrip(";").strip()}


def check_query(query: str) -> None:
    q = query.strip().rstrip(";").strip()
    if not q:
        raise ValueError("Enter the SELECT query that returns the import's columns.")
    if len(q) > 10_000:
        raise ValueError("The query is too long (10,000 characters at most).")
    if not re.match(r"^(select|with)\b", q, re.I):
        raise ValueError("Only a SELECT query is allowed.")
    if ";" in q:
        raise ValueError("Only one statement is allowed (no ';' inside the query).")
    if re.search(r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|exec|execute|call|copy|"
                 r"attach|pragma|into)\b", re.sub(r"'[^']*'", "''", q), re.I):
        raise ValueError("The query may only read: statements that change data are not allowed.")


def _folder_path(folder: str) -> Path:
    root = import_root()
    p = (root / folder).resolve()
    if not p.is_relative_to(root):
        raise ValueError("Folder must be inside the import folder.")
    return p


def env_names() -> list[str]:
    """ERP_* variables the server has (names only, never values), for the form."""
    names = {k for k in os.environ if ENV_NAME.match(k)}
    if DEMO_ERP.exists():
        names.add("ERP_DEMO_URL")
    return sorted(names)


def _db_url(name: str) -> str:
    url = os.environ.get(name, "").strip()
    if not url and name == "ERP_DEMO_URL" and DEMO_ERP.exists():
        return f"sqlite:///{DEMO_ERP}"  # the demo's stand-in for an ERP reporting database
    if not url:
        raise ConnectionError_(f"The server has no {name} environment variable: set it to the ERP database address "
                               f"(e.g. oracle+oracledb://user:password@host/service) and restart.")
    return url


# =========================================================================== reading the source

def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time(0) else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if isinstance(v, (float, Decimal)):
        f = float(v)
        return str(int(f)) if f.is_integer() else repr(f)
    return str(v)


def _read_database(c: DataConnection) -> tuple[str, str]:
    url = _db_url(c.config["url_env"])
    check_query(c.config["query"])
    max_rows = config.max_import_rows()
    try:
        eng = create_engine(url, poolclass=NullPool)
    except Exception as e:  # bad URL or a driver that is not installed
        raise ConnectionError_(f"Cannot use the address in {c.config['url_env']}: {type(e).__name__}: {e}")
    try:
        with eng.connect() as conn:
            if eng.dialect.name == "postgresql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text("SET LOCAL statement_timeout = 120000"))
            res = conn.execute(text(c.config["query"]))
            cols = [k.lower() for k in res.keys()]
            rows = res.fetchmany(max_rows + 1)
            conn.rollback()  # never keep anything, whatever the query did
    except SQLAlchemyError as e:
        msg = str(getattr(e, "orig", e)).splitlines()[0][:300]
        raise ConnectionError_(f"The database refused the query: {msg}")
    finally:
        eng.dispose()
    if len(rows) > max_rows:
        raise ConnectionError_(f"The query returns more than {max_rows:,} rows, the import limit. Narrow it, "
                               "for example to open lines only.")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([_cell(v) for v in r])
    return buf.getvalue(), "query"


def _read_folder(c: DataConnection) -> tuple[str, str]:
    from .xlsx_read import XlsxError, to_csv
    try:
        folder = _folder_path(c.config["folder"])
    except ValueError as e:
        raise ConnectionError_(str(e))
    if not folder.is_dir():
        raise ConnectionError_(f"The folder {c.config['folder']} does not exist under the import folder.")
    files = [p for p in folder.iterdir() if p.is_file() and fnmatch.fnmatch(p.name, c.config["pattern"])
             and p.suffix.lower() in FILE_TYPES]
    if not files:
        raise ConnectionError_(f"No file matching {c.config['pattern']} in {c.config['folder']}.")
    newest = max(files, key=lambda p: (p.stat().st_mtime, p.name))
    size = newest.stat().st_size
    if size > config.max_upload_bytes():
        raise ConnectionError_(f"{newest.name} is {size / 1048576:.1f} MB; the limit is "
                               f"{config.max_upload_bytes() / 1048576:.1f} MB.")
    data = newest.read_bytes()
    if newest.suffix.lower() == ".xlsx":
        try:
            content, _ = to_csv(data, prefer=c.entity)
        except XlsxError as e:
            raise ConnectionError_(f"{newest.name}: {e}")
    else:
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = data.decode("cp1252")
    return content, newest.name


def fetch(c: DataConnection) -> tuple[str, str]:
    """(CSV text, where it came from)."""
    return _read_folder(c) if c.kind == "folder" else _read_database(c)


def test_connection(db: Session, c: DataConnection) -> dict:
    """Read the source and check it like a preview, without importing or saving anything."""
    try:
        content, source = fetch(c)
    except ConnectionError_ as e:
        return {"ok": False, "message": str(e)}
    res = importer.analyse(db, c.entity, content)
    db.rollback()
    head = content.splitlines()[:6]
    return {"ok": not res["header_errors"], "source": source, "rows": importer.count_rows(content),
            "header_errors": res["header_errors"], "unknown_columns": res["unknown_columns"], "counts": res["counts"],
            "sample": head,
            "message": "; ".join(res["header_errors"]) or f"Read {plural(importer.count_rows(content), 'row')} from {source}."}


# =========================================================================== running

def last_good(db: Session, conn_id: int) -> Optional[ConnectionRun]:
    return db.scalars(select(ConnectionRun).where(ConnectionRun.connection_id == conn_id,
                                                  ConnectionRun.status.in_(GOOD))
                      .order_by(ConnectionRun.id.desc()).limit(1)).first()


def run_connection(db: Session, c: DataConnection, trigger: str = "manual", user: str = "system",
                   scheduled_for: Optional[date] = None) -> Optional[ConnectionRun]:
    """Read, preview and (unless stopped) commit. Commits. Returns None when another scheduler already
    took this connection's slot for the day."""
    run = ConnectionRun(connection_id=c.id, trigger=trigger, started_by=user, scheduled_for=scheduled_for,
                        started_at=utcnow(), status="running", counts={}, message="")
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None

    def finish(status: str, message: str):
        run.status, run.message, run.finished_at = status, message, utcnow()
        S.audit(db, user, "connection.run", "data_connection", c.id,
                {"name": c.name, "trigger": trigger, "status": status, "batch_id": run.batch_id, "source": run.source})
        db.commit()
        return run

    try:
        content, source = fetch(c)
    except ConnectionError_ as e:
        return finish("failed", str(e))
    except OSError as e:
        return finish("failed", f"Cannot read the source: {e}")
    run.source = source[:300]
    run.rows = importer.count_rows(content)
    run.content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if run.rows > config.max_import_rows():
        return finish("failed", f"{run.rows:,} rows; the import limit is {config.max_import_rows():,}.")
    prev = last_good(db, c.id)
    if prev is not None and prev.content_hash == run.content_hash:
        return finish("no_change", f"Same data as run #{prev.id}: nothing to import.")
    pv = importer.preview(db, c.entity, content, f"{c.name} - {source}"[:200], f"connection:{c.id}")
    batch = db.get(ImportBatch, pv["batch_id"])
    run.batch_id = batch.id
    run.counts = dict(pv["counts"])
    if pv["header_errors"]:
        return finish("failed", "; ".join(pv["header_errors"]))
    errors = pv["counts"].get("error", 0)
    if errors and c.on_errors == "stop":
        return finish("stopped", f"{plural(errors, 'row')} {'has' if errors == 1 else 'have'} errors, so nothing was imported (this connection stops on "
                                 f"errors). Fix the source, or open batch #{batch.id} on Imports to import the valid rows.")
    summary = importer.commit(db, batch, f"connection:{c.id}")
    S.audit(db, user, "import_commit", "import_batch", batch.id,
            {"entity": batch.entity, "filename": batch.filename, "applied": summary["applied"], "connection": c.id})
    run.counts = dict(summary["applied"])
    a = summary["applied"]
    msg = f"{a['create']} new, {a['update']} changed, {a['unchanged']} unchanged"
    if errors:
        msg += f"; {plural(errors, 'row')} with errors skipped (see batch #{batch.id})"
    return finish("partial" if errors else "ok", msg + ".")


def next_run(c: DataConnection, now: datetime) -> Optional[datetime]:
    if not c.enabled or not c.schedule_time:
        return None
    hh, mm = (int(x) for x in c.schedule_time.split(":"))
    today_at = datetime.combine(S.today(), time(hh, mm))
    return today_at if now.time() < time(hh, mm) else today_at + timedelta(days=1)


def due(db: Session, now: datetime) -> list[DataConnection]:
    t = S.today()
    out = []
    for c in db.scalars(select(DataConnection).where(DataConnection.enabled.is_(True),
                                                     DataConnection.schedule_time.is_not(None))
                        .order_by(DataConnection.schedule_time, DataConnection.id)):
        hh, mm = (int(x) for x in c.schedule_time.split(":"))
        if now.time() < time(hh, mm):
            continue
        if db.scalars(select(ConnectionRun.id).where(ConnectionRun.connection_id == c.id,
                                                     ConnectionRun.scheduled_for == t)).first():
            continue
        out.append(c)
    return out


def run_due(db: Session, now: Optional[datetime] = None) -> list[ConnectionRun]:
    """Run every connection whose time has come today and that has not run for today. A day the
    scheduler missed is not repeated: the next run brings the latest data. Refreshes the queue once."""
    now = now or datetime.now()
    runs = []
    for c in due(db, now):
        r = run_connection(db, c, "schedule", "scheduler", scheduled_for=S.today())
        if r is not None:
            runs.append(r)
    if any(r.status in GOOD for r in runs):
        from . import queue
        queue.refresh(db, "scheduled_import", "scheduler")
    return runs


_thread: Optional[threading.Thread] = None


def start_background(interval_s: int = 60) -> None:
    """In-process scheduler (RUN_SCHEDULER=1): checks for due connections every minute. Safe with
    several processes: the per-day slot is a unique key, so only one of them runs a connection."""
    global _thread
    if _thread is not None:
        return

    def loop():
        from .db import SessionLocal
        while True:
            try:
                with SessionLocal() as db:
                    for r in run_due(db):
                        log.info("connection %s: %s %s", r.connection_id, r.status, r.message)
            except Exception:  # keep the scheduler alive; the run row shows the failure
                log.exception("scheduled imports failed")
            _time.sleep(interval_s)

    _thread = threading.Thread(target=loop, name="scheduled-imports", daemon=True)
    _thread.start()


def connection_out(db: Session, c: DataConnection, now: Optional[datetime] = None) -> dict:
    now = now or datetime.now()
    last = db.scalars(select(ConnectionRun).where(ConnectionRun.connection_id == c.id)
                      .order_by(ConnectionRun.id.desc()).limit(1)).first()
    nr = next_run(c, now)
    # today's time has passed with no scheduled run: it runs at the scheduler's next check
    waiting = bool(nr and nr.date() > S.today() and not db.scalars(
        select(ConnectionRun.id).where(ConnectionRun.connection_id == c.id,
                                       ConnectionRun.scheduled_for == S.today())).first())
    cfg = dict(c.config)
    return {"id": c.id, "name": c.name, "entity": c.entity, "kind": c.kind, "config": cfg,
            "schedule_time": c.schedule_time, "on_errors": c.on_errors, "enabled": c.enabled,
            "created_by": c.created_by, "created_at": c.created_at.isoformat(timespec="seconds"),
            "next_run": nr.isoformat(timespec="minutes") if nr else None,
            "todays_run_waiting": waiting,
            "env_set": bool(c.kind != "database" or os.environ.get(cfg.get("url_env", ""))
                            or (cfg.get("url_env") == "ERP_DEMO_URL" and DEMO_ERP.exists())),
            "last_run": run_out(last) if last else None}


def run_out(r: ConnectionRun) -> dict:
    return {"id": r.id, "trigger": r.trigger, "started_by": r.started_by,
            "started_at": r.started_at.isoformat(timespec="seconds"),
            "finished_at": r.finished_at.isoformat(timespec="seconds") if r.finished_at else None,
            "scheduled_for": r.scheduled_for.isoformat() if r.scheduled_for else None,
            "status": r.status, "source": r.source, "rows": r.rows, "batch_id": r.batch_id, "counts": r.counts,
            "message": r.message}


# =========================================================================== API keys

KEY_PREFIX = "srk_"
RATE_PER_MINUTE = 120
_calls: dict[int, deque] = defaultdict(deque)
_calls_lock = threading.Lock()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_key(db: Session, name: str, days: int, user: str) -> tuple[ApiKey, str]:
    token = KEY_PREFIX + secrets.token_urlsafe(32)
    k = ApiKey(name=name.strip(), prefix=token[:10], key_hash=_hash(token), created_by=user,
               expires_on=S.today() + timedelta(days=days), use_count=0)
    db.add(k)
    db.flush()
    return k, token


def key_for(db: Session, token: Optional[str]) -> Optional[ApiKey]:
    """The live key for a token, or None (unknown, revoked and expired keys look the same)."""
    if not token or not token.startswith(KEY_PREFIX) or len(token) > 100:
        return None
    k = db.scalars(select(ApiKey).where(ApiKey.key_hash == _hash(token))).first()
    if k is None or k.revoked_at is not None or k.expires_on < S.today():
        return None
    return k


def rate_ok(key_id: int, now: Optional[float] = None) -> bool:
    now = _time.monotonic() if now is None else now
    with _calls_lock:
        q = _calls[key_id]
        while q and q[0] <= now - 60:
            q.popleft()
        if len(q) >= RATE_PER_MINUTE:
            return False
        q.append(now)
        return True


def key_out(k: ApiKey) -> dict:
    t = S.today()
    status = "revoked" if k.revoked_at else "expired" if k.expires_on < t else "active"
    return {"id": k.id, "name": k.name, "prefix": k.prefix, "created_by": k.created_by,
            "created_at": k.created_at.isoformat(timespec="seconds"), "expires_on": k.expires_on.isoformat(),
            "status": status, "revoked_at": k.revoked_at.isoformat(timespec="seconds") if k.revoked_at else None,
            "revoked_by": k.revoked_by,
            "last_used_at": k.last_used_at.isoformat(timespec="seconds") if k.last_used_at else None,
            "use_count": k.use_count}
