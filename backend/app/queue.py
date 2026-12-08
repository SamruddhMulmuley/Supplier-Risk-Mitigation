"""The Daily Exceptions queue (Batch 2).

services.daily_exceptions() *detects* conditions. This module turns them into a
persistent, worked queue:

* refresh() stores every detected condition as an ExceptionItem keyed by a stable
  key, so people's work on it (acknowledge, assign, snooze, resolve, comments)
  survives the next data load. It runs after imports, source edits, on the first
  request of a new day, and on demand.
* A condition that is no longer detected is marked `cleared` (by the system).
  If it comes back it is reopened.
* An item someone acknowledged, snoozed or resolved is reopened automatically if it
  gets worse: severity goes up, or the shortage date moves earlier.
* Each refresh is recorded as an ExceptionRun; the last run of a day is that day's
  snapshot, which feeds the trend and the morning digest.
"""
from __future__ import annotations

import time
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import services as S
from .models import Action, Decision, ExceptionEvent, ExceptionItem, ExceptionRun, User, utcnow

HORIZON_DAYS = 28
SEV = {"high": 0, "medium": 1, "low": 2}
CRIT = {"A": 0, "B": 1, "C": 2}
ACTIVE = ("open", "acknowledged")
ALL_STATUSES = ("open", "acknowledged", "snoozed", "resolved", "cleared")
# Response targets: an open item should be acknowledged (or acted on) within this many hours.
SLA_HOURS = {"high": 24, "medium": 72, "low": None}
MAX_SNOOZE_DAYS = 30


def _d(v) -> Optional[date]:
    return date.fromisoformat(v) if isinstance(v, str) and v else (v if isinstance(v, date) else None)


def _shortage_date(e: dict) -> Optional[date]:
    if e.get("shortage_date_now"):
        return _d(e["shortage_date_now"])
    return _d(e["key_date"]) if e["type"] == "projected_shortage" else None


def _event(db: Session, it: ExceptionItem, user: str, kind: str, note: str = "", **details):
    db.add(ExceptionEvent(item_id=it.id, at=utcnow(), username=user, kind=kind, note=note, details=details))


def _set_status(it: ExceptionItem, status: str):
    it.status = status
    it.status_changed_at = utcnow()
    if status != "snoozed":
        it.snoozed_until = None


# --------------------------------------------------------------------------- refresh

def refresh(db: Session, trigger: str, user: str = "system") -> dict:
    """Recompute exceptions and reconcile them with the stored queue. Commits."""
    t0 = time.monotonic()
    t, now = S.today(), utcnow()
    from .evaluation import sync_actions  # certificates and reviews that need an owner to act
    from .portal import run_chasing  # today's reminders to suppliers (before escalations are counted)
    run_chasing(db, t)
    acts = sync_actions(db, t)
    computed = S.daily_exceptions(db, HORIZON_DAYS)["exceptions"]
    items = {i.key: i for i in db.scalars(select(ExceptionItem))}
    c = Counter()
    seen = set()
    for e in computed:
        key = e["id"]
        if key in seen:
            continue
        seen.add(key)
        sd = _shortage_date(e)
        it = items.get(key)
        if it is None:
            it = ExceptionItem(key=key, type=e["type"], part_id=e["part_id"], plant_id=e["plant_id"],
                               severity=e["severity"], key_date=_d(e["key_date"]), shortage_date=sd, status="open",
                               owner=e["owner"], first_seen_at=now, last_seen_at=now, status_changed_at=now,
                               payload=e)
            db.add(it)
            db.flush()
            _event(db, it, "system", "created", e["title"], severity=e["severity"])
            c["new"] += 1
            continue

        worse_sev = SEV[e["severity"]] < SEV[it.severity]
        earlier = sd is not None and (it.shortage_date is None or sd < it.shortage_date)
        worse = worse_sev or earlier
        if it.status == "cleared":
            _set_status(it, "open")
            it.occurrences += 1
            it.cleared_at = None
            it.acknowledged_by = it.acknowledged_at = None
            _event(db, it, "system", "reappeared", "The condition is back after it had cleared.")
            c["reappeared"] += 1
        elif worse:
            why = []
            if worse_sev:
                why.append(f"severity {it.severity} -> {e['severity']}")
            if earlier:
                why.append(f"shortage date {it.shortage_date or 'none'} -> {sd}")
            _event(db, it, "system", "worsened", "; ".join(why), was_status=it.status)
            c["worsened"] += 1
            if it.status in ("acknowledged", "snoozed", "resolved"):
                _set_status(it, "open")
                it.acknowledged_by = it.acknowledged_at = None
                c["reopened"] += 1
        if it.status == "snoozed" and it.snoozed_until and it.snoozed_until <= t:
            _set_status(it, "open")
            _event(db, it, "system", "snooze_ended", f"Snooze until {t} ended.")
            c["woke"] += 1
        it.severity, it.key_date, it.shortage_date = e["severity"], _d(e["key_date"]), sd
        it.payload, it.last_seen_at = e, now
        if not it.owner_set_by_user and it.owner != e["owner"]:
            it.owner = e["owner"]

    for key, it in items.items():
        if key not in seen and it.status != "cleared":
            _event(db, it, "system", "cleared", "Condition no longer detected in the latest data.", was_status=it.status)
            _set_status(it, "cleared")
            it.cleared_at = now
            c["cleared"] += 1

    db.flush()
    active = db.scalars(select(ExceptionItem).where(ExceptionItem.status.in_(ACTIVE))).all()
    by_status = dict(db.execute(select(ExceptionItem.status, func.count()).group_by(ExceptionItem.status)).all())
    counts = {**{k: c.get(k, 0) for k in ("new", "worsened", "reopened", "cleared", "reappeared", "woke")},
              "active": len(active), "active_high": sum(1 for i in active if i.severity == "high"),
              "by_status": {s: by_status.get(s, 0) for s in ALL_STATUSES},
              "by_type": dict(Counter(i.type for i in active)),
              "actions_created": acts["created"], "actions_closed": acts["closed"]}
    from .leadership import record_snapshot  # the day's leadership figures, for trends and monthly reports
    record_snapshot(db, t)
    run = ExceptionRun(ran_at=now, as_of=t, trigger=trigger, triggered_by=user,
                       duration_ms=int((time.monotonic() - t0) * 1000), counts=counts)
    db.add(run)
    db.commit()
    return {"run_id": run.id, "ran_at": now.isoformat(), "trigger": trigger, **counts}


def last_run(db: Session) -> Optional[ExceptionRun]:
    return db.scalars(select(ExceptionRun).order_by(ExceptionRun.id.desc()).limit(1)).first()


def ensure_fresh(db: Session) -> None:
    """The queue is precomputed; recompute only when it has never run or it is a new day."""
    r = last_run(db)
    if r is None or r.as_of != S.today():
        refresh(db, "new_day" if r else "first_run")


# --------------------------------------------------------------------------- reading

def _sla(it: ExceptionItem, now: datetime) -> dict:
    hours = SLA_HOURS.get(it.severity)
    if hours is None:
        return {"sla_due_at": None, "sla_breached": False}
    due = it.first_seen_at + timedelta(hours=hours)
    return {"sla_due_at": due.isoformat(), "sla_breached": it.status == "open" and now > due}


def item_out(it: ExceptionItem, now: datetime, stats: dict | None = None) -> dict:
    st = (stats or {}).get(it.id, {})
    return {**it.payload, "id": it.key, "item_id": it.id, "status": it.status, "owner": it.owner,
            "severity": it.severity, "owner_set_by_user": it.owner_set_by_user,
            "snoozed_until": S._iso(it.snoozed_until), "acknowledged_by": it.acknowledged_by,
            "first_seen_at": it.first_seen_at.isoformat(), "last_seen_at": it.last_seen_at.isoformat(),
            "status_changed_at": it.status_changed_at.isoformat(),
            "cleared_at": it.cleared_at.isoformat() if it.cleared_at else None,
            "age_hours": round((now - it.first_seen_at).total_seconds() / 3600, 1),
            "is_new": now - it.first_seen_at < timedelta(hours=24), "occurrences": it.occurrences,
            "comments": st.get("comments", 0), "last_event": st.get("last"), **_sla(it, now)}


def _stats(db: Session, ids: list[int]) -> dict:
    if not ids:
        return {}
    out: dict = {i: {"comments": 0, "last": None} for i in ids}
    for iid, n in db.execute(select(ExceptionEvent.item_id, func.count()).where(
            ExceptionEvent.item_id.in_(ids), ExceptionEvent.kind == "comment").group_by(ExceptionEvent.item_id)):
        out[iid]["comments"] = n
    last_ids = select(func.max(ExceptionEvent.id)).where(ExceptionEvent.item_id.in_(ids)).group_by(ExceptionEvent.item_id)
    for ev in db.scalars(select(ExceptionEvent).where(ExceptionEvent.id.in_(last_ids))):
        out[ev.item_id]["last"] = {"at": ev.at.isoformat(), "by": ev.username, "kind": ev.kind, "note": ev.note}
    return out


def _sort_key(it: ExceptionItem):
    p = it.payload
    return (p.get("key_date", ""), SEV[it.severity], CRIT.get(p.get("criticality"), 3), -(p.get("impact_units") or 0))


def list_items(db: Session, status: str = "active") -> list[dict]:
    q = select(ExceptionItem)
    if status == "active":
        q = q.where(ExceptionItem.status.in_(ACTIVE))
    elif status != "all":
        if status not in ALL_STATUSES:
            raise HTTPException(400, f"status must be active, all or one of {ALL_STATUSES}")
        q = q.where(ExceptionItem.status == status)
    items = sorted(db.scalars(q).all(), key=_sort_key)
    now = utcnow()
    stats = _stats(db, [i.id for i in items])
    return [item_out(i, now, stats) for i in items]


def status_counts(db: Session) -> dict:
    rows = dict(db.execute(select(ExceptionItem.status, func.count()).group_by(ExceptionItem.status)).all())
    out = {s: rows.get(s, 0) for s in ALL_STATUSES}
    out["active"] = out["open"] + out["acknowledged"]
    return out


def item_detail(db: Session, item_id: int) -> dict:
    it = _get(db, item_id)
    evs = db.scalars(select(ExceptionEvent).where(ExceptionEvent.item_id == it.id).order_by(ExceptionEvent.id)).all()
    return {**item_out(it, utcnow(), _stats(db, [it.id])),
            "events": [{"id": e.id, "at": e.at.isoformat(), "by": e.username, "kind": e.kind, "note": e.note,
                        "details": e.details} for e in evs]}


def history(db: Session, days: int = 14) -> list[dict]:
    """The last run of each day = that day's snapshot of the queue."""
    since = S.today() - timedelta(days=days - 1)
    runs = db.scalars(select(ExceptionRun).where(ExceptionRun.as_of >= since).order_by(ExceptionRun.id)).all()
    per_day: dict[date, dict] = {}
    for r in runs:
        d = per_day.setdefault(r.as_of, {"date": r.as_of.isoformat(), "runs": 0, "new": 0, "cleared": 0,
                                         "worsened": 0})
        d["runs"] += 1
        for k in ("new", "cleared", "worsened"):
            d[k] += r.counts.get(k, 0)
        d.update(active=r.counts.get("active", 0), active_high=r.counts.get("active_high", 0),
                 last_run_at=r.ran_at.isoformat(), by_type=r.counts.get("by_type", {}))
    return [per_day[k] for k in sorted(per_day)]


# --------------------------------------------------------------------------- workflow

ACTIONS = ("acknowledge", "assign", "snooze", "resolve", "reopen", "comment")


def _get(db: Session, item_id: int) -> ExceptionItem:
    it = db.get(ExceptionItem, item_id)
    if it is None:
        raise HTTPException(404, "exception not found")
    return it


def act(db: Session, it: ExceptionItem, user: User, action: str, note: str = "", owner: str | None = None,
        until: date | None = None, commit: bool = True) -> ExceptionItem:
    note = (note or "").strip()
    who = user.username
    if action not in ACTIONS:
        raise HTTPException(400, f"unknown action {action!r}")
    if it.status == "cleared" and action != "comment":
        raise HTTPException(409, "This exception has cleared (the condition is gone); you can only comment on it.")
    if action == "acknowledge":
        if it.status != "open":
            raise HTTPException(409, f"Only open items can be acknowledged (this one is {it.status}).")
        _set_status(it, "acknowledged")
        it.acknowledged_by, it.acknowledged_at = who, utcnow()
    elif action == "assign":
        if not owner or db.scalars(select(User).where(User.username == owner)).first() is None:
            raise HTTPException(400, f"Unknown user {owner!r}")
        if owner == it.owner:
            raise HTTPException(409, f"Already assigned to {owner}.")
        prev = it.owner
        it.owner, it.owner_set_by_user = owner, True
        note = note or f"{prev} -> {owner}"
    elif action == "snooze":
        t = S.today()
        if not note:
            raise HTTPException(400, "Say why you are snoozing it.")
        if until is None or until <= t or until > t + timedelta(days=MAX_SNOOZE_DAYS):
            raise HTTPException(400, f"Snooze until a date after today and at most {MAX_SNOOZE_DAYS} days ahead.")
        _set_status(it, "snoozed")
        it.snoozed_until = until
    elif action == "resolve":
        if not note:
            raise HTTPException(400, "Say what was done to resolve it.")
        if it.status == "resolved":
            raise HTTPException(409, "Already resolved.")
        _set_status(it, "resolved")
    elif action == "reopen":
        if it.status == "open":
            raise HTTPException(409, "Already open.")
        _set_status(it, "open")
        it.acknowledged_by = it.acknowledged_at = None
    elif action == "comment":
        if not note:
            raise HTTPException(400, "Comment is empty.")
    details = {"owner": it.owner} if action == "assign" else ({"until": until.isoformat()} if action == "snooze" else {})
    _event(db, it, who, action if action != "acknowledge" else "acknowledged", note, **details)
    if action != "comment":
        S.audit(db, who, f"exception_{action}", "exception", it.id, {"key": it.key, "note": note, **details})
    if commit:
        db.commit()
    return it


# --------------------------------------------------------------------------- morning digest

def awaiting_decisions(db: Session, user: User) -> list[Decision]:
    decs = db.scalars(select(Decision)).all()
    if user.role == "approver":
        return [d for d in decs if d.status in ("proposed", "completed")]
    return [d for d in decs if d.status == "approved" and d.owner == user.username]


def digest(db: Session, user: User) -> dict:
    """What changed in the last 24 hours, and what is waiting for this person."""
    ensure_fresh(db)
    now = utcnow()
    since = now - timedelta(hours=24)
    items = {i.id: i for i in db.scalars(select(ExceptionItem))}
    stats = _stats(db, list(items))
    out = lambda its: [item_out(i, now, stats) for i in sorted(its, key=_sort_key)]  # noqa: E731
    active = [i for i in items.values() if i.status in ACTIVE]
    worsened_ids = set(db.scalars(select(ExceptionEvent.item_id).where(
        ExceptionEvent.kind == "worsened", ExceptionEvent.at >= since)).all())
    woke_ids = set(db.scalars(select(ExceptionEvent.item_id).where(
        ExceptionEvent.kind.in_(("snooze_ended", "reappeared")), ExceptionEvent.at >= since)).all())
    mine = [i for i in active if i.owner == user.username]
    scope = active if user.role == "approver" else mine
    sections = {
        "new": out([i for i in active if i.first_seen_at >= since]),
        "worsened": out([items[i] for i in worsened_ids if items[i].status in ACTIVE]),
        "back": out([items[i] for i in woke_ids if items[i].status in ACTIVE]),
        "mine": out(mine),
        "overdue": out([i for i in scope if _sla(i, now)["sla_breached"]]),
        "cleared": out([i for i in items.values() if i.cleared_at and i.cleared_at >= since]),
    }
    from .main import _decision  # local import: avoid a cycle at module load
    from .evaluation import action_out
    decs = [_decision(d, db) for d in awaiting_decisions(db, user)]
    t = S.today()
    acts = [action_out(a, db, t) for a in db.scalars(
        select(Action).where(Action.status == "open", Action.owner == user.username,
                             Action.due_date <= t + timedelta(days=7)).order_by(Action.due_date))]
    from .team import unread_mentions
    mentions = unread_mentions(db, user.username)
    return {"user": {"username": user.username, "display_name": user.display_name, "role": user.role},
            "as_of": S.today().isoformat(), "since": since.isoformat(), "generated_at": now.isoformat(),
            "counts": {**{k: len(v) for k, v in sections.items()}, "decisions": len(decs), "actions": len(acts),
                       "actions_overdue": sum(1 for a in acts if a["overdue"]),
                       "mentions": len(mentions),
                       "active": len(active), "active_high": sum(1 for i in active if i.severity == "high")},
            **sections, "decisions": decs, "actions": acts, "mentions": mentions}


def _esc(s) -> str:
    import html
    return html.escape(str(s if s is not None else ""))


def digest_html(d: dict, app_url: str = "http://localhost:5173") -> str:
    """E-mail friendly HTML (inline styles, no scripts, no external assets)."""
    c = d["counts"]
    first = d["user"]["display_name"].split()[0]

    def rows(items, limit=8):
        if not items:
            return '<p style="color:#5b6675;margin:4px 0 12px">Nothing.</p>'
        trs = "".join(
            f'<tr><td style="padding:6px 8px;border-bottom:1px solid #eef1f5;white-space:nowrap">'
            f'<span style="display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;'
            f'background:{"#fde8e6" if e["severity"] == "high" else "#fff4d6" if e["severity"] == "medium" else "#eef1f5"}">'
            f'{_esc(e["severity"])}</span></td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eef1f5"><b>{_esc(e["part_number"])}</b> @ {_esc(e["plant_code"])}'
            f'<br><a href="{app_url}/exceptions?item={e["item_id"]}" style="color:#2d6cdf">{_esc(e["title"])}</a></td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eef1f5;color:#5b6675">{_esc(e["owner"])}</td></tr>'
            for e in items[:limit])
        more = f'<p style="color:#5b6675;font-size:12px">+ {len(items) - limit} more in the app</p>' if len(items) > limit else ""
        return f'<table style="border-collapse:collapse;width:100%;font-size:13px">{trs}</table>{more}'

    def section(title, key):
        return f'<h3 style="font-size:15px;margin:18px 0 6px">{title} ({len(d[key])})</h3>{rows(d[key])}'

    dec = "".join(f'<li>#{x["id"]} {_esc(x["option"])} — {_esc(x["part_number"])} @ {_esc(x["plant_code"])} '
                  f'({_esc(x["status"])}, due {_esc(x["due_date"])})</li>' for x in d["decisions"][:8]) \
        or '<li style="color:#5b6675">Nothing waiting for you.</li>'
    act = "".join(f'<li>{"<b style=\'color:#c0392b\'>overdue</b> " if x["overdue"] else ""}{_esc(x["title"])} '
                  f'— due {_esc(x["due_date"])}</li>' for x in d.get("actions", [])[:8]) \
        or '<li style="color:#5b6675">Nothing due this week.</li>'
    men = "".join(f'<li><b>{_esc(x["actor_name"])}</b> on <a href="{app_url}{x["link"]}" style="color:#2d6cdf">'
                  f'{_esc(x["entity_label"])}</a>: {_esc(x["excerpt"])}</li>' for x in d.get("mentions", [])[:8])
    men_html = (f'<h3 style="font-size:15px;margin:18px 0 6px">Mentioned you ({len(d["mentions"])})</h3>'
                f'<ul style="font-size:13px;margin:0;padding-left:18px">{men}</ul>') if d.get("mentions") else ""
    return f"""<!doctype html><html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1b2430;max-width:680px;margin:0 auto;padding:16px">
<p style="color:#5b6675;font-size:12px;margin:0">Supplier Risk &amp; Resilience · morning summary · {_esc(d["as_of"])}</p>
<h2 style="margin:6px 0 4px">Good morning, {_esc(first)}</h2>
<p style="margin:0 0 12px">Since yesterday: <b>{c["new"]}</b> new, <b>{c["worsened"]}</b> got worse, <b>{c["cleared"]}</b> cleared.
You own <b>{c["mine"]}</b> open {'item' if c["mine"] == 1 else 'items'}; <b>{c["overdue"]}</b> past response target; <b>{c["decisions"]}</b> {'decision' if c["decisions"] == 1 else 'decisions'} waiting for you.</p>
{men_html}{section("Got worse", "worsened")}{section("New since yesterday", "new")}{section("Back on the list", "back")}
{section("Past response target", "overdue")}{section("Assigned to you", "mine")}
<h3 style="font-size:15px;margin:18px 0 6px">Decisions waiting for you ({c["decisions"]})</h3><ul style="font-size:13px;margin:0;padding-left:18px">{dec}</ul>
<h3 style="font-size:15px;margin:18px 0 6px">Your supplier actions due this week ({c["actions"]})</h3><ul style="font-size:13px;margin:0;padding-left:18px">{act}</ul>
{section("Cleared since yesterday", "cleared")}
<p style="margin-top:24px"><a href="{app_url}/home" style="background:#2d6cdf;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none">Open My day</a></p>
<p style="color:#8a94a3;font-size:11px;margin-top:24px">Generated {_esc(d["generated_at"][:16].replace("T", " "))} UTC from the exceptions queue.</p>
</body></html>"""
