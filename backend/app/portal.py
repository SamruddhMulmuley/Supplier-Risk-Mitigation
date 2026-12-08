"""Batch 10: working with suppliers.

- Portal links: a supplier gets a link with a random token. Only its SHA-256 hash is stored. The token
  opens the portal for that one supplier and nothing else: it is never accepted by the internal API,
  and every portal query is filtered to the supplier's own sites.
- PO responses: in the portal a supplier confirms an open PO line or gives a new date with a reason.
  The new date is applied to the PO line at once (with its commit history), so the exceptions
  queue sees it; the buyer then keys it into the ERP and marks the response as entered. If a later
  ERP import still carries the old date, the ERP wins and the response shows "ERP not updated".
- Surveys: a capacity and continuity questionnaire per supplier, answered in the portal and
  compared with what the app already knows (lead times, demand, tier-2 links).
- Chasing: once a day the app writes one reminder per supplier listing every PO line it should
  confirm or re-date and every overdue survey. A line is chased again after CHASE_EVERY_DAYS; after
  ESCALATE_AFTER reminders with no answer the buyer gets a Supplier Action. Reminders are written
  to the outbox folder as .eml files: sending them is left to the mail relay (no network calls).
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chain as CH, services as S
from .db import BACKEND_DIR
from .models import (ApprovedSource, ChaseMessage, DemandLine, POCommitHistory, POLine, PortalAccess, PortalResponse,
                     ReceiptRecord, Supplier, SupplierSite, Survey, Tier2Link, User, utcnow)
from .text import plural

LINK_DAYS = 90
MAX_LINK_DAYS = 365
MAX_ACTIVE_LINKS = 5
CONFIRM_AFTER_DAYS = 2      # an unconfirmed PO line is chased once it is this old
CHASE_EVERY_DAYS = 3        # the same line is not chased again sooner than this
ESCALATE_AFTER = 3          # reminders with no answer before the buyer gets an action
SURVEY_DAYS = 14
LEAD_TIME_SLACK = 3         # days either way before a quoted lead time is worth a note
SURVEY_TITLE = "Capacity and continuity survey"


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def outbox_dir() -> Path:
    return Path(os.environ.get("CHASE_OUTBOX", Path(BACKEND_DIR) / "outbox" / "chase"))


def app_url() -> str:
    return os.environ.get("APP_URL", "http://localhost:5173").rstrip("/")


# =========================================================================== portal links

def link_out(a: PortalAccess, t: date) -> dict:
    state = "revoked" if a.revoked_at else "expired" if a.expires_on < t else "active"
    return {"id": a.id, "label": a.label, "created_by": a.created_by, "created_at": a.created_at.isoformat(timespec="seconds"),
            "expires_on": a.expires_on.isoformat(), "revoked_at": a.revoked_at.isoformat(timespec="seconds") if a.revoked_at else None,
            "revoked_by": a.revoked_by, "last_used_at": a.last_used_at.isoformat(timespec="seconds") if a.last_used_at else None,
            "state": state}


def create_link(db: Session, sup: Supplier, label: str, days: int, user: User, t: date) -> tuple[PortalAccess, str]:
    if not 1 <= days <= MAX_LINK_DAYS:
        raise HTTPException(422, f"a link lasts 1 to {MAX_LINK_DAYS} days")
    active = [a for a in db.scalars(select(PortalAccess).where(PortalAccess.supplier_id == sup.id))
              if not a.revoked_at and a.expires_on >= t]
    if len(active) >= MAX_ACTIVE_LINKS:
        raise HTTPException(409, f"{sup.name} already has {MAX_ACTIVE_LINKS} active links: revoke one first")
    token = secrets.token_urlsafe(32)
    a = PortalAccess(supplier_id=sup.id, token_hash=_hash(token), label=label.strip(), created_by=user.username,
                     created_at=utcnow(), expires_on=t + timedelta(days=days))
    db.add(a)
    db.flush()
    return a, token


def access_for(db: Session, token: Optional[str], t: date) -> PortalAccess:
    """The portal's only way in. The same answer for unknown, revoked and expired links."""
    if not token or len(token) > 200:
        raise HTTPException(401, "This portal link is not valid. Ask your buyer for a new one.")
    a = db.scalars(select(PortalAccess).where(PortalAccess.token_hash == _hash(token))).first()
    if a is None or a.revoked_at or a.expires_on < t:
        raise HTTPException(401, "This portal link is not valid or has expired. Ask your buyer for a new one.")
    a.last_used_at = utcnow()
    return a


def portal_user(a: PortalAccess) -> str:
    return f"portal:{a.supplier.code}"


# =========================================================================== PO lines

def _site_ids(db: Session, supplier_id: int) -> list[int]:
    return list(db.scalars(select(SupplierSite.id).where(SupplierSite.supplier_id == supplier_id)))


def _needs(po: POLine, t: date) -> Optional[str]:
    if po.status != "open" or po.in_transit:
        return None
    if po.commit_date is not None and po.commit_date < t:
        return "new_date"
    if not po.confirmed:
        return "confirm"
    return None


def _last_response(db: Session, po_id: int) -> Optional[PortalResponse]:
    return db.scalars(select(PortalResponse).where(PortalResponse.po_line_id == po_id)
                      .order_by(PortalResponse.id.desc())).first()


def portal_po_lines(db: Session, supplier_id: int, t: date) -> list[dict]:
    rows = db.scalars(select(POLine).where(POLine.site_id.in_(_site_ids(db, supplier_id)), POLine.status == "open")
                      .order_by(POLine.commit_date, POLine.po_number, POLine.line_number)).all()
    out = []
    for po in rows:
        last = _last_response(db, po.id)
        out.append({"id": po.id, "po_number": po.po_number, "line_number": po.line_number,
                    "part_number": po.part.part_number, "description": po.part.description,
                    "ship_to": po.plant.name, "site_code": po.site.code, "qty": po.qty, "uom": po.uom,
                    "order_date": _iso(po.order_date), "commit_date": _iso(po.commit_date),
                    "confirmed": po.confirmed, "in_transit": po.in_transit, "needs": _needs(po, t),
                    "last_response": {"kind": last.kind, "at": last.at.isoformat(timespec="minutes"),
                                      "new_date": _iso(last.new_date), "reason": last.reason} if last else None})
    return out


def _own_line(db: Session, a: PortalAccess, po_id: int) -> POLine:
    po = db.get(POLine, po_id)
    if po is None or po.site.supplier_id != a.supplier_id:  # never reveal another supplier's lines
        raise HTTPException(404, "PO line not found")
    if po.status != "open":
        raise HTTPException(409, f"PO {po.po_number}/{po.line_number} is {po.status}")
    if po.in_transit:
        raise HTTPException(409, f"PO {po.po_number}/{po.line_number} is already in transit")
    return po


def respond(db: Session, a: PortalAccess, po_id: int, kind: str, t: date, new_date: Optional[date] = None,
            reason: str = "") -> PortalResponse:
    po = _own_line(db, a, po_id)
    old = po.commit_date
    if kind == "confirm":
        if po.commit_date is None:
            raise HTTPException(422, "this line has no date to confirm: give a date")
        if po.commit_date < t:
            raise HTTPException(422, "this date has passed: give a new date")
        po.confirmed = True
    elif kind == "new_date":
        if new_date is None or new_date < t:
            raise HTTPException(422, "the new date must be today or later")
        if new_date > t + timedelta(days=365):
            raise HTTPException(422, "the new date must be within a year")
        if new_date == po.commit_date:
            raise HTTPException(422, "that is the current date: confirm it instead")
        if len(reason.strip()) < 5:
            raise HTTPException(422, "say why the date changes (at least 5 characters)")
        now = utcnow()
        po.previous_commit_date, po.commit_date, po.commit_changed_at = po.commit_date, new_date, now
        if po.original_commit_date is None:
            po.original_commit_date = old
        po.confirmed = True
        db.add(POCommitHistory(po_line_id=po.id, commit_date=new_date, recorded_at=now))
    else:
        raise HTTPException(404, "unknown response")
    r = PortalResponse(supplier_id=a.supplier_id, po_line_id=po.id, access_id=a.id, kind=kind, old_date=old,
                       new_date=new_date if kind == "new_date" else old, reason=reason.strip(), at=utcnow())
    db.add(r)
    db.flush()
    S.audit(db, portal_user(a), "portal_" + kind, "po_line", po.id,
            {"po": f"{po.po_number}/{po.line_number}", "old_date": _iso(old), "new_date": _iso(r.new_date),
             "reason": r.reason, "link_id": a.id})
    return r


def response_out(r: PortalResponse) -> dict:
    po = r.po_line
    return {"id": r.id, "supplier_id": r.supplier_id, "supplier": r.supplier.name, "po_line_id": po.id,
            "po": f"{po.po_number}/{po.line_number}", "part_number": po.part.part_number, "plant_code": po.plant.code,
            "site_code": po.site.code, "buyer": po.buyer, "kind": r.kind, "old_date": _iso(r.old_date),
            "new_date": _iso(r.new_date), "moved_days": (r.new_date - r.old_date).days if r.kind == "new_date" and r.old_date and r.new_date else None,
            "reason": r.reason, "at": r.at.isoformat(timespec="minutes"),
            "erp_date": _iso(po.commit_date), "in_sync": po.commit_date == r.new_date,
            "acknowledged_by": r.acknowledged_by,
            "acknowledged_at": r.acknowledged_at.isoformat(timespec="minutes") if r.acknowledged_at else None}


# =========================================================================== surveys

def survey_parts(db: Session, supplier_id: int) -> list[dict]:
    srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.site_id.in_(_site_ids(db, supplier_id)),
                                                   ApprovedSource.approval_status.in_(CH.LISTED_STATUSES))
                      .order_by(ApprovedSource.id)).all()
    return [{"source_id": s.id, "part_number": s.part.part_number, "description": s.part.description,
             "site_code": s.site.code, "ship_to": s.plant.code} for s in srcs]


def survey_out(db: Session, x: Survey, t: date, portal: bool = False) -> dict:
    out = {"id": x.id, "title": x.title, "status": x.status, "due_date": x.due_date.isoformat(),
           "overdue": x.status == "sent" and x.due_date < t, "sent_at": x.sent_at.isoformat(timespec="minutes"),
           "answered_at": x.answered_at.isoformat(timespec="minutes") if x.answered_at else None,
           "answers": x.answers, "parts": survey_parts(db, x.supplier_id)}
    if not portal:
        out.update(supplier_id=x.supplier_id, supplier=x.supplier.name, sent_by=x.sent_by, reviewed_by=x.reviewed_by,
                   reviewed_at=x.reviewed_at.isoformat(timespec="minutes") if x.reviewed_at else None,
                   review_note=x.review_note)
    return out


def send_survey(db: Session, sup: Supplier, user: User, t: date, due_days: int = SURVEY_DAYS) -> Survey:
    if not 1 <= due_days <= 90:
        raise HTTPException(422, "due in 1 to 90 days")
    if db.scalars(select(Survey).where(Survey.supplier_id == sup.id, Survey.status == "sent")).first():
        raise HTTPException(409, f"{sup.name} already has an unanswered survey")
    if not survey_parts(db, sup.id):
        raise HTTPException(422, f"{sup.name} is not a source for any part: nothing to ask")
    x = Survey(supplier_id=sup.id, title=SURVEY_TITLE, status="sent", sent_by=user.username, sent_at=utcnow(),
               due_date=t + timedelta(days=due_days), review_note="")
    db.add(x)
    db.flush()
    return x


def answer_survey(db: Session, a: PortalAccess, sid: int, answers: dict) -> Survey:
    x = db.get(Survey, sid)
    if x is None or x.supplier_id != a.supplier_id:
        raise HTTPException(404, "survey not found")
    if x.status not in ("sent", "answered"):
        raise HTTPException(409, f"this survey is {x.status}")
    allowed = {p["source_id"] for p in survey_parts(db, a.supplier_id)}
    bad = [p["source_id"] for p in answers["parts"] if p["source_id"] not in allowed]
    if bad:
        raise HTTPException(422, f"unknown part line(s): {bad}")
    x.answers, x.answered_at, x.status = answers, utcnow(), "answered"
    S.audit(db, portal_user(a), "portal_answer", "survey", x.id, {"link_id": a.id})
    return x


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def survey_review(db: Session, x: Survey, t: date) -> dict:
    """The answers next to what the app knows: lead times, demand, tier-2 links on file."""
    if not x.answers:
        return {"parts": [], "sub_suppliers": []}
    parts = []
    for p in x.answers["parts"]:
        src = db.get(ApprovedSource, p["source_id"])
        lts = [(r.received_date - r.order_date).days for r in db.scalars(select(ReceiptRecord).where(
            ReceiptRecord.site_id == src.site_id, ReceiptRecord.part_id == src.part_id,
            ReceiptRecord.plant_id == src.plant_id)) if r.order_date]
        measured = round(sum(lts) / len(lts), 1) if lts else None
        demand = db.scalars(select(DemandLine.qty).where(DemandLine.part_id == src.part_id, DemandLine.plant_id == src.plant_id,
                                                         DemandLine.demand_date >= t,
                                                         DemandLine.demand_date < t + timedelta(days=28))).all()
        week = sum(demand) / 4 if demand else None
        cap = p.get("capacity_per_week")
        quoted = p.get("lead_time_days")
        notes = []
        if quoted is not None and measured is not None:
            if quoted < measured - LEAD_TIME_SLACK:
                notes.append(f"Quotes {quoted} d, but orders have taken {measured:g} d from order to receipt on average")
            elif quoted > measured + LEAD_TIME_SLACK:
                notes.append(f"Quotes {quoted} d, longer than the {measured:g} d orders have taken so far")
        if cap is not None and week:
            if cap < week:
                notes.append(f"Could cover {round(cap / week * 100)}% of your demand ({week:g}/week) if your other sources stopped")
            if p.get("utilisation_pct") is not None and p["utilisation_pct"] >= 90:
                notes.append(f"Running at {p['utilisation_pct']:g}%: little room for a surge")
        parts.append({**p, "part_number": src.part.part_number, "site_code": src.site.code, "ship_to": src.plant.code,
                      "demand_per_week": round(week, 1) if week else None,
                      "covers_pct": round(cap / week * 100) if cap is not None and week else None, "notes": notes,
                      "lead_time_measured": measured})
    links = db.scalars(select(Tier2Link).where(Tier2Link.site_id.in_(_site_ids(db, x.supplier_id)))).all()
    on_file = {_norm(l.tier2_name): l for l in links}
    subs = []
    for i, s in enumerate(x.answers.get("sub_suppliers") or []):
        hit = on_file.get(_norm(s["name"]))
        subs.append({**s, "index": i, "on_file": bool(hit), "tier2_code": hit.tier2_code if hit else None})
    return {"parts": parts, "sub_suppliers": subs}


def add_declared_tier2(db: Session, x: Survey, index: int, site_id: int) -> Tier2Link:
    if not x.answers or not 0 <= index < len(x.answers.get("sub_suppliers") or []):
        raise HTTPException(404, "no such sub-supplier in the answers")
    site = db.get(SupplierSite, site_id)
    if site is None or site.supplier_id != x.supplier_id:
        raise HTTPException(422, "pick one of this supplier's sites")
    s = x.answers["sub_suppliers"][index]
    code = (re.sub(r"[^A-Z0-9]+", "-", s["name"].upper()).strip("-")[:24] or "TIER2") + (
        f"-{s['city'][:3].upper()}" if s.get("city") else "")
    material = s.get("material") or "unspecified"
    if db.scalars(select(Tier2Link).where(Tier2Link.site_id == site_id, Tier2Link.tier2_code == code,
                                          Tier2Link.material == material)).first():
        raise HTTPException(409, f"{s['name']} is already on file for {site.code}")
    link = Tier2Link(site_id=site_id, tier2_code=code, tier2_name=s["name"], material=material, city=s.get("city") or "",
                     country=s.get("country") or "", verified=False)
    db.add(link)
    db.flush()
    return link


# =========================================================================== chasing

def _po_ref(po: POLine) -> str:
    return f"{po.po_number}/{po.line_number}"


def _history(db: Session, supplier_id: int) -> list[ChaseMessage]:
    return db.scalars(select(ChaseMessage).where(ChaseMessage.supplier_id == supplier_id)
                      .order_by(ChaseMessage.chase_date)).all()


def _chases_since(msgs: list[ChaseMessage], key: str, since: Optional[datetime]) -> list[date]:
    return [m.chase_date for m in msgs if any(i["key"] == key for i in m.items)
            and (since is None or m.created_at > since)]


def chase_items(db: Session, sup: Supplier, t: date, msgs: Optional[list[ChaseMessage]] = None) -> list[dict]:
    """What the supplier still owes us, with how many times each item has been chased since its last answer."""
    msgs = _history(db, sup.id) if msgs is None else msgs
    items = []
    lines = db.scalars(select(POLine).where(POLine.site_id.in_(_site_ids(db, sup.id)), POLine.status == "open")
                       .order_by(POLine.commit_date, POLine.po_number)).all()
    for po in lines:
        need = _needs(po, t)
        if need == "confirm" and (po.order_date is None or po.order_date > t - timedelta(days=CONFIRM_AFTER_DAYS)):
            continue
        if need is None:
            continue
        key = f"po:{po.id}:{need}"
        last = _last_response(db, po.id)
        prev = _chases_since(msgs, key, last.at if last else None)
        detail = (f"{po.qty:g} {po.uom} of {po.part.part_number} for {po.plant.name}, "
                  + (f"due {po.commit_date.isoformat()}: please give a new date" if need == "new_date"
                     else f"ordered {po.order_date.isoformat()}, date {_iso(po.commit_date) or 'not given'}: please confirm"))
        items.append({"key": key, "kind": need, "po_line_id": po.id, "ref": _po_ref(po), "detail": detail,
                      "buyer": po.buyer, "count": len(prev), "last_chased": _iso(prev[-1]) if prev else None})
    for x in db.scalars(select(Survey).where(Survey.supplier_id == sup.id, Survey.status == "sent")):
        if x.due_date < t:
            key = f"survey:{x.id}"
            prev = _chases_since(msgs, key, None)
            items.append({"key": key, "kind": "survey", "survey_id": x.id, "ref": x.title,
                          "detail": f"due {x.due_date.isoformat()}: please answer it in the portal",
                          "buyer": x.sent_by, "count": len(prev), "last_chased": _iso(prev[-1]) if prev else None})
    return items


def _due_now(i: dict, t: date) -> bool:
    return i["last_chased"] is None or date.fromisoformat(i["last_chased"]) <= t - timedelta(days=CHASE_EVERY_DAYS)


def _body(sup: Supplier, items: list[dict]) -> str:
    hello = f"Dear {sup.contact_name}," if sup.contact_name else "Hello,"
    lines = "\n".join(f"  - {i['ref']}: {i['detail']}" + (f" (reminder {i['count'] + 1})" if i["count"] else "")
                      for i in items)
    return (f"{hello}\n\nWe still need your answer on the following:\n\n{lines}\n\n"
            f"Please answer in the supplier portal ({app_url()}/portal) with the link your buyer sent you. "
            "If you no longer have it, reply to this e-mail and we will send a new one.\n\n"
            "Thank you,\nSupply chain team\n\n(This reminder was written automatically by the Supplier Risk app.)")


def run_chasing(db: Session, t: date, user: str = "system", force: bool = False) -> list[ChaseMessage]:
    """One reminder per supplier per day, with every item that is due a chase. Idempotent for the day."""
    out = []
    for sup in db.scalars(select(Supplier).order_by(Supplier.code)):
        if not (sup.auto_chase or force):
            continue
        msgs = _history(db, sup.id)
        if any(m.chase_date == t for m in msgs):
            continue
        items = [i for i in chase_items(db, sup, t, msgs) if _due_now(i, t)]
        if not items:
            continue
        m = ChaseMessage(supplier_id=sup.id, chase_date=t, to_email=sup.contact_email or "",
                         subject=f"{sup.name}: {plural(len(items), 'item')} waiting for your answer",
                         body=_body(sup, items), items=items, created_by=user, created_at=utcnow(),
                         status="queued" if sup.contact_email else "no_contact")
        db.add(m)
        out.append(m)
    db.flush()
    return out


def message_out(m: ChaseMessage) -> dict:
    return {"id": m.id, "supplier_id": m.supplier_id, "supplier": m.supplier.name, "chase_date": m.chase_date.isoformat(),
            "to_email": m.to_email, "subject": m.subject, "body": m.body, "items": m.items, "status": m.status,
            "written_path": m.written_path, "written_at": m.written_at.isoformat(timespec="minutes") if m.written_at else None,
            "created_by": m.created_by}


def write_outbox(db: Session) -> list[ChaseMessage]:
    """Write every queued reminder as a plain-text .eml file for the mail relay to send."""
    out = []
    for m in db.scalars(select(ChaseMessage).where(ChaseMessage.status == "queued").order_by(ChaseMessage.id)):
        folder = outbox_dir() / m.chase_date.isoformat()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{m.supplier.code}.eml"
        path.write_text(f"To: {m.to_email}\nSubject: {m.subject}\nContent-Type: text/plain; charset=utf-8\n\n{m.body}\n")
        m.status, m.written_path, m.written_at = "written", str(path), utcnow()
        out.append(m)
    return out


def wanted_actions(db: Session, t: date) -> dict[str, dict]:
    """For evaluation.sync_actions: an item chased ESCALATE_AFTER times with no answer goes to the buyer."""
    wanted = {}
    for sup in db.scalars(select(Supplier)):
        for i in chase_items(db, sup, t):
            if i["count"] >= ESCALATE_AFTER:
                what = "a new date" if i["kind"] == "new_date" else "an answer" if i["kind"] == "survey" else "a confirmation"
                wanted[f"chase:{i['key']}"] = dict(
                    source="supplier_response", supplier_id=sup.id, site_id=None,
                    title=f"No answer from {sup.name} on {i['ref']} after {i['count']} reminders: call for {what}",
                    owner=i["buyer"] or sup.owner or "unassigned", due_date=t + timedelta(days=1))
    return wanted


def chasing_overview(db: Session, t: date) -> dict:
    sups = db.scalars(select(Supplier).order_by(Supplier.name)).all()
    rows = []
    for sup in sups:
        items = chase_items(db, sup, t)
        rows.append({"supplier_id": sup.id, "supplier": sup.name, "contact_email": sup.contact_email,
                     "auto_chase": sup.auto_chase, "waiting": len(items),
                     "due_today": sum(1 for i in items if _due_now(i, t)),
                     "escalated": sum(1 for i in items if i["count"] >= ESCALATE_AFTER), "items": items})
    msgs = db.scalars(select(ChaseMessage).order_by(ChaseMessage.chase_date.desc(), ChaseMessage.id.desc()).limit(100)).all()
    return {"as_of": t.isoformat(), "suppliers": [r for r in rows if r["waiting"]],
            "messages": [message_out(m) for m in msgs],
            "rules": {"confirm_after_days": CONFIRM_AFTER_DAYS, "chase_every_days": CHASE_EVERY_DAYS,
                      "escalate_after": ESCALATE_AFTER},
            "queued": sum(1 for m in msgs if m.status == "queued"), "outbox": str(outbox_dir())}


def supplier_portal_card(db: Session, sup: Supplier, t: date) -> dict:
    links = db.scalars(select(PortalAccess).where(PortalAccess.supplier_id == sup.id).order_by(PortalAccess.id.desc())).all()
    resp = db.scalars(select(PortalResponse).where(PortalResponse.supplier_id == sup.id)
                      .order_by(PortalResponse.id.desc()).limit(10)).all()
    surveys = db.scalars(select(Survey).where(Survey.supplier_id == sup.id).order_by(Survey.id.desc())).all()
    latest = next((s for s in surveys if s.answers), None)
    return {"contact_name": sup.contact_name, "contact_email": sup.contact_email, "auto_chase": sup.auto_chase,
            "links": [link_out(a, t) for a in links], "responses": [response_out(r) for r in resp],
            "waiting": chase_items(db, sup, t),
            "surveys": [{"id": s.id, "status": s.status, "due_date": s.due_date.isoformat(),
                         "overdue": s.status == "sent" and s.due_date < t} for s in surveys],
            "continuity": (latest.answers or {}).get("bcp") if latest else None,
            "continuity_as_of": latest.answered_at.isoformat(timespec="minutes") if latest and latest.answered_at else None}


def counts(db: Session) -> dict:
    return {"supplier_responses_new": len(db.scalars(select(PortalResponse.id).where(PortalResponse.acknowledged_at.is_(None))).all()),
            "surveys_to_review": len(db.scalars(select(Survey.id).where(Survey.status == "answered")).all())}
