"""HTTP endpoints for working with suppliers (rules in portal.py).

/api/portal/*  : the supplier portal. Authenticated ONLY by the X-Portal-Token header (a link token);
                 demo identities and SSO tokens are not accepted here, and the token is accepted nowhere else.
everything else: internal, for the buying team, with the usual roles.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import portal as PT, queue, services as S
from .auth import current_user, require
from .db import get_db
from .models import ChaseMessage, PortalAccess, PortalResponse, Supplier, Survey, User, utcnow

router = APIRouter()


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- portal (token only)

def portal_access(x_portal_token: Optional[str] = Header(default=None), db: Session = Depends(get_db)) -> PortalAccess:
    a = PT.access_for(db, x_portal_token, S.today())
    db.commit()  # last used
    return a


class NewDateIn(_Strict):
    new_date: date
    reason: str = Field(min_length=5, max_length=500)


class SurveyPartIn(_Strict):
    source_id: int
    capacity_per_week: Optional[float] = Field(None, ge=0, le=10_000_000)
    utilisation_pct: Optional[float] = Field(None, ge=0, le=100)
    lead_time_days: Optional[int] = Field(None, ge=0, le=365)


class ContinuityIn(_Strict):
    has_plan: bool
    last_tested: Optional[date] = None
    alternate_site: str = Field("", max_length=200)


class SubSupplierIn(_Strict):
    name: str = Field(min_length=2, max_length=120)
    city: str = Field("", max_length=100)
    country: str = Field("", max_length=64)
    material: str = Field("", max_length=120)


class AnswersIn(_Strict):
    parts: list[SurveyPartIn] = Field(max_length=200)
    bcp: ContinuityIn
    sub_suppliers: list[SubSupplierIn] = Field(default_factory=list, max_length=30)
    risks: str = Field("", max_length=2000)


@router.get("/api/portal/me")
def portal_me(a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    sup = a.supplier
    owner = db.scalars(select(User).where(User.username == sup.owner)).first()
    return {"supplier": sup.name, "supplier_code": sup.code, "contact_name": sup.contact_name,
            "sites": [{"code": s.code, "name": s.name, "city": s.city} for s in sup.sites],
            "buyer": owner.display_name if owner else None, "link": {"label": a.label, "expires_on": a.expires_on.isoformat()}}


@router.get("/api/portal/po-lines")
def portal_lines(a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    return PT.portal_po_lines(db, a.supplier_id, S.today())


def _after_response(db: Session, a: PortalAccess, r) -> dict:
    db.commit()
    queue.refresh(db, "portal", PT.portal_user(a))  # the exceptions queue and chase escalations see it now
    line = next(x for x in PT.portal_po_lines(db, a.supplier_id, S.today()) if x["id"] == r.po_line_id) \
        if r.po_line.status == "open" else None
    return {"ok": True, "line": line}


@router.post("/api/portal/po-lines/{po_id}/confirm")
def portal_confirm(po_id: int, a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    return _after_response(db, a, PT.respond(db, a, po_id, "confirm", S.today()))


@router.post("/api/portal/po-lines/{po_id}/new-date")
def portal_new_date(po_id: int, body: NewDateIn, a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    return _after_response(db, a, PT.respond(db, a, po_id, "new_date", S.today(), body.new_date, body.reason))


@router.get("/api/portal/surveys")
def portal_surveys(a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    t = S.today()
    return [PT.survey_out(db, x, t, portal=True) for x in db.scalars(
        select(Survey).where(Survey.supplier_id == a.supplier_id, Survey.status.in_(("sent", "answered", "reviewed")))
        .order_by(Survey.id.desc()))]


@router.post("/api/portal/surveys/{sid}/answer")
def portal_answer(sid: int, body: AnswersIn, a: PortalAccess = Depends(portal_access), db: Session = Depends(get_db)):
    x = PT.answer_survey(db, a, sid, body.model_dump(mode="json"))
    db.commit()
    queue.refresh(db, "portal", PT.portal_user(a))
    return PT.survey_out(db, x, S.today(), portal=True)


# --------------------------------------------------------------------------- internal: settings and links

def _supplier(db: Session, sid: int) -> Supplier:
    s = db.get(Supplier, sid)
    if s is None:
        raise HTTPException(404, "supplier not found")
    return s


class PortalSettingsIn(_Strict):
    contact_name: Optional[str] = Field(None, max_length=120)
    contact_email: Optional[str] = Field(None, max_length=200, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    auto_chase: Optional[bool] = None


class LinkIn(_Strict):
    label: str = Field(min_length=3, max_length=120)
    days: int = Field(PT.LINK_DAYS, ge=1, le=PT.MAX_LINK_DAYS)


@router.get("/api/suppliers/{sid}/portal")
def supplier_portal(sid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PT.supplier_portal_card(db, _supplier(db, sid), S.today())


@router.patch("/api/suppliers/{sid}/portal")
def supplier_portal_settings(sid: int, body: PortalSettingsIn, db: Session = Depends(get_db),
                             user: User = Depends(require("analyst"))):
    sup = _supplier(db, sid)
    changes = {}
    for k, v in body.model_dump(exclude_none=True).items():
        v = v.strip() if isinstance(v, str) else v
        if getattr(sup, k) != v:
            changes[k] = [getattr(sup, k), v]
            setattr(sup, k, v)
    if changes:
        S.audit(db, user.username, "update", "supplier", sid, {"portal": changes})
    db.commit()
    return PT.supplier_portal_card(db, sup, S.today())


@router.post("/api/suppliers/{sid}/portal-links")
def create_portal_link(sid: int, body: LinkIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    sup = _supplier(db, sid)
    a, token = PT.create_link(db, sup, body.label, body.days, user, S.today())
    S.audit(db, user.username, "create", "portal_link", a.id, {"supplier_id": sid, "label": a.label,
                                                                "expires_on": a.expires_on.isoformat()})
    db.commit()
    # the token is returned once and never stored
    return {**PT.link_out(a, S.today()), "token": token, "url": f"{PT.app_url()}/portal#t={token}"}


@router.post("/api/portal-links/{lid}/revoke")
def revoke_portal_link(lid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    a = db.get(PortalAccess, lid)
    if a is None:
        raise HTTPException(404, "link not found")
    if a.revoked_at is None:
        a.revoked_at, a.revoked_by = utcnow(), user.username
        S.audit(db, user.username, "revoke", "portal_link", lid, {"supplier_id": a.supplier_id, "label": a.label})
        db.commit()
    return PT.link_out(a, S.today())


# --------------------------------------------------------------------------- internal: responses

@router.get("/api/supplier-responses")
def supplier_responses(status: str = "new", db: Session = Depends(get_db), _: User = Depends(current_user)):
    q = select(PortalResponse).order_by(PortalResponse.id.desc())
    if status == "new":
        q = q.where(PortalResponse.acknowledged_at.is_(None))
    return [PT.response_out(r) for r in db.scalars(q.limit(200))]


@router.post("/api/supplier-responses/{rid}/ack")
def ack_response(rid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    r = db.get(PortalResponse, rid)
    if r is None:
        raise HTTPException(404, "response not found")
    if r.acknowledged_at is None:
        r.acknowledged_by, r.acknowledged_at = user.username, utcnow()
        S.audit(db, user.username, "acknowledge", "portal_response", rid,
                {"po": f"{r.po_line.po_number}/{r.po_line.line_number}", "new_date": PT._iso(r.new_date)})
        db.commit()
    return PT.response_out(r)


# --------------------------------------------------------------------------- internal: surveys

class SurveyIn(_Strict):
    supplier_id: int
    due_days: int = Field(PT.SURVEY_DAYS, ge=1, le=90)


class ReviewIn(_Strict):
    note: str = Field("", max_length=1000)


class DeclaredTier2In(_Strict):
    index: int
    site_id: int


@router.get("/api/surveys")
def surveys(db: Session = Depends(get_db), _: User = Depends(current_user)):
    t = S.today()
    return [{k: v for k, v in PT.survey_out(db, x, t).items() if k not in ("answers", "parts")}
            for x in db.scalars(select(Survey).order_by(Survey.id.desc()))]


@router.post("/api/surveys")
def send_survey(body: SurveyIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    sup = _supplier(db, body.supplier_id)
    x = PT.send_survey(db, sup, user, S.today(), body.due_days)
    S.audit(db, user.username, "send", "survey", x.id, {"supplier_id": sup.id, "due_date": x.due_date.isoformat()})
    db.commit()
    return PT.survey_out(db, x, S.today())


def _survey(db: Session, sid: int) -> Survey:
    x = db.get(Survey, sid)
    if x is None:
        raise HTTPException(404, "survey not found")
    return x


@router.get("/api/surveys/{sid}")
def survey_detail(sid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    x = _survey(db, sid)
    t = S.today()
    return {**PT.survey_out(db, x, t), "review": PT.survey_review(db, x, t),
            "sites": [{"id": s.id, "code": s.code} for s in x.supplier.sites]}


@router.post("/api/surveys/{sid}/review")
def review_survey(sid: int, body: ReviewIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    x = _survey(db, sid)
    if x.status != "answered":
        raise HTTPException(409, f"survey is {x.status}; only an answered survey can be reviewed")
    x.status, x.reviewed_by, x.reviewed_at, x.review_note = "reviewed", user.username, utcnow(), body.note.strip()
    S.audit(db, user.username, "review", "survey", sid, {"note": x.review_note})
    db.commit()
    return survey_detail(sid, db, user)


@router.post("/api/surveys/{sid}/cancel")
def cancel_survey(sid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    x = _survey(db, sid)
    if x.status != "sent":
        raise HTTPException(409, f"survey is {x.status}")
    x.status = "cancelled"
    S.audit(db, user.username, "cancel", "survey", sid, {})
    db.commit()
    queue.refresh(db, "survey", user.username)
    return survey_detail(sid, db, user)


@router.post("/api/surveys/{sid}/tier2")
def survey_add_tier2(sid: int, body: DeclaredTier2In, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    x = _survey(db, sid)
    link = PT.add_declared_tier2(db, x, body.index, body.site_id)
    S.audit(db, user.username, "create", "tier2_link", link.id,
            {"from_survey": sid, "site_id": link.site_id, "tier2_code": link.tier2_code, "verified": False})
    db.commit()
    return survey_detail(sid, db, user)


# --------------------------------------------------------------------------- internal: chasing

@router.get("/api/chasing")
def chasing(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PT.chasing_overview(db, S.today())


@router.post("/api/chasing/run")
def chasing_run(db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    made = PT.run_chasing(db, S.today(), user.username)
    S.audit(db, user.username, "run", "chasing", None, {"messages": [m.id for m in made]})
    db.commit()
    queue.refresh(db, "chasing", user.username)
    return {"created": len(made), **PT.chasing_overview(db, S.today())}


@router.post("/api/chasing/write")
def chasing_write(db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    done = PT.write_outbox(db)
    S.audit(db, user.username, "write", "chasing", None, {"messages": [m.id for m in done]})
    db.commit()
    return {"written": len(done), "paths": [m.written_path for m in done], **PT.chasing_overview(db, S.today())}


@router.get("/api/chasing/{mid}")
def chase_message(mid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    m = db.get(ChaseMessage, mid)
    if m is None:
        raise HTTPException(404, "message not found")
    return PT.message_out(m)
