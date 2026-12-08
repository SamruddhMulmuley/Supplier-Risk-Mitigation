from __future__ import annotations

import os

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import team as TM
from . import chain as CH, portal as PT, quality as QL, signals as SG, config, evaluation as EV, importer, paging as P, queue, schemas as SC, services as S
from .auth import current_user, require
from .db import Base, get_db, init_engine
from .models import (utcnow, RiskAlert, Containment, CorrectiveAction, BomLine, Product, Action, ApprovedSource, Assessment, AuditLog, CapacityPool, Decision, DemandHistory, ImportBatch, Incident, IncidentSite,
                     Part, Plant, POCommitHistory, POLine, QualificationEvidence, Scenario, Supplier, SupplierSite,
                     SupplierStatusDecision, User)

@asynccontextmanager
async def lifespan(_app):
    from . import db as dbmod
    if dbmod.engine is None:
        eng = init_engine()
        from . import migrate
        migrate.upgrade(eng)  # schema changes only ever come from migrations
        with dbmod.SessionLocal() as s:
            if s.scalars(select(User)).first() is None:  # first start: load the synthetic demo
                from . import seed
                seed.seed(s)
    if os.environ.get("RUN_SCHEDULER", "").strip() in ("1", "true", "yes"):
        from .integrations import start_background
        start_background()  # scheduled imports in this process (else run `python -m app.scheduler` from cron)
    yield


app = FastAPI(title="Supplier Risk & Resilience API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])
from .limits import BodySizeLimit  # noqa: E402

app.add_middleware(BodySizeLimit)  # added last = outermost: refuses oversized bodies before anything reads them


def iso(d):
    return d.isoformat() if d else None


def row(obj, *fields):
    out = {}
    for f in fields:
        v = getattr(obj, f)
        out[f] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


# ------------------------------------------------------------------ identity & reference data

@app.get("/api/me", response_model=SC.UserOut)
def me(user: User = Depends(current_user)):
    return row(user, "id", "username", "display_name", "role", "title")


@app.get("/api/auth/config")
def auth_config():
    """Public: tells the UI whether to show the demo picker or the SSO sign-in."""
    from . import oidc
    return oidc.public_config()


@app.get("/api/users", response_model=list[SC.UserOut])
def users(db: Session = Depends(get_db), x_demo_user: Optional[str] = Header(default=None),
          authorization: Optional[str] = Header(default=None)):
    # Demo mode: public on purpose, the login picker needs it. SSO mode: sign-in required.
    q = select(User)
    if config.auth_mode() == "oidc":
        current_user(x_demo_user, authorization, db)
    else:
        q = q.where(User.auth_source == "demo")  # SSO accounts cannot sign in through the picker
    return [row(u, "id", "username", "display_name", "role", "title") for u in db.scalars(q)]


@app.get("/api/meta")
def meta(db: Session = Depends(get_db), _=Depends(current_user)):
    return {"today": S.today().isoformat(),
            "plants": [row(p, "id", "code", "name", "inspection_days") | {"receipt_cutoff": iso(p.receipt_cutoff)}
                       for p in db.scalars(select(Plant))],
            "sites": [{"id": s.id, "code": s.code, "name": s.name, "supplier": s.supplier.name,
                       "supplier_id": s.supplier_id, "city": s.city, "country": s.country}
                      for s in db.scalars(select(SupplierSite).order_by(SupplierSite.code))],
            "parts": [row(p, "id", "part_number", "description", "uom", "criticality", "current_revision",
                          "shortage_cost_per_unit_day") for p in db.scalars(select(Part).order_by(Part.part_number))],
            "users": [row(u, "username", "display_name", "role") for u in db.scalars(select(User))]}


# ------------------------------------------------------------------ exceptions

@app.get("/api/exceptions")
def exceptions(status: str = "active", db: Session = Depends(get_db), _=Depends(current_user)):
    """The worked queue. status: active (open + acknowledged, default), all, or one status."""
    queue.ensure_fresh(db)
    r = queue.last_run(db)
    return {"as_of": S.today().isoformat(), "horizon_days": queue.HORIZON_DAYS, "status": status,
            "exceptions": queue.list_items(db, status), "counts": queue.status_counts(db),
            "last_refresh": {"at": r.ran_at.isoformat(), "trigger": r.trigger, "by": r.triggered_by,
                             "duration_ms": r.duration_ms} if r else None,
            "freshness": S.data_freshness(db)}


@app.post("/api/exceptions/refresh")
def exceptions_refresh(db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    return queue.refresh(db, "manual", user.username)


@app.get("/api/exceptions/history")
def exceptions_history(days: int = 14, db: Session = Depends(get_db), _=Depends(current_user)):
    queue.ensure_fresh(db)
    return queue.history(db, max(1, min(days, 90)))


@app.get("/api/exceptions/{item_id}")
def exception_detail(item_id: int, db: Session = Depends(get_db), _=Depends(current_user)):
    return queue.item_detail(db, item_id)


class ExceptionActionIn(BaseModel):
    note: str = ""
    owner: Optional[str] = None
    until: Optional[date] = None


@app.post("/api/exceptions/{item_id}/{action}")
def exception_action(item_id: int, action: str, body: ExceptionActionIn, db: Session = Depends(get_db),
                     user: User = Depends(require("analyst"))):
    it = queue._get(db, item_id)
    queue.act(db, it, user, action, body.note, body.owner, body.until)
    return queue.item_detail(db, item_id)


class BulkActionIn(ExceptionActionIn):
    item_ids: list[int] = Field(min_length=1, max_length=200)
    action: str


@app.post("/api/exceptions-bulk")
def exception_bulk(body: BulkActionIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    """All or nothing: if any item cannot take the action, none are changed."""
    if body.action not in ("acknowledge", "assign", "snooze", "resolve"):
        raise HTTPException(400, "bulk supports acknowledge, assign, snooze and resolve")
    try:
        for iid in body.item_ids:
            it = queue._get(db, iid)
            try:
                queue.act(db, it, user, body.action, body.note, body.owner, body.until, commit=False)
            except HTTPException as e:
                raise HTTPException(e.status_code, f"{it.payload.get('part_number')} @ {it.payload.get('plant_code')}: {e.detail}")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"changed": len(body.item_ids)}


@app.get("/api/digest")
def my_digest(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return queue.digest(db, user)


@app.get("/api/digest/preview", response_class=HTMLResponse)
def my_digest_html(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return queue.digest_html(queue.digest(db, user))


@app.get("/api/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Home page and navigation badges: what needs this user today."""
    queue.ensure_fresh(db)
    items = queue.list_items(db, "active")
    decs = db.scalars(select(Decision)).all()
    awaiting = queue.awaiting_decisions(db, user)
    mine = [e for e in items if e["owner"] == user.username]
    my_acts = db.scalars(select(Action).where(Action.status == "open", Action.owner == user.username)
                         .order_by(Action.due_date.is_(None), Action.due_date)).all()
    since = utcnow() - timedelta(hours=24)
    return {
        "today": S.today().isoformat(),
        "counts": {
            "exceptions": len(items),
            "high": sum(1 for e in items if e["severity"] == "high"),
            "mine": len(mine),
            "mine_high": sum(1 for e in mine if e["severity"] == "high"),
            "shortages": sum(1 for e in items if e["type"] == "projected_shortage"),
            "moved": sum(1 for e in items if e.get("moves_shortage")),
            "backup_gaps": sum(1 for e in items if e["type"] == "backup_gap"),
            "new": sum(1 for e in items if e["is_new"]),
            "sla_breached": sum(1 for e in items if e["sla_breached"]),
            "unacknowledged_high": sum(1 for e in items if e["severity"] == "high" and e["status"] == "open"),
            "open_incidents": len(db.scalars(select(Incident).where(Incident.status != "closed")).all()),
            "decisions_awaiting_me": len(awaiting),
            "overdue_decisions": sum(1 for d in decs if d.status in ("proposed", "approved") and d.due_date < S.today()),
            "my_actions": len(my_acts),
            "my_overdue_actions": sum(1 for a in my_acts if a.due_date and a.due_date < S.today()),
            "alerts_new": db.scalar(select(func.count()).select_from(RiskAlert).where(RiskAlert.status == "new")) or 0,
            "containments_open": db.scalar(select(func.count()).select_from(Containment).where(
                Containment.status == "open")) or 0,
            "cars_overdue": db.scalar(select(func.count()).select_from(CorrectiveAction).where(
                CorrectiveAction.stage.in_(QL.STAGES), CorrectiveAction.stage_due < S.today())) or 0,
            **PT.counts(db),
        },
        "my_actions": [EV.action_out(a, db, S.today()) for a in my_acts[:6]],
        "my_exceptions": mine[:8],
        "top_exceptions": [e for e in items if e["severity"] == "high"][:8],
        "decisions_awaiting_me": [_decision(d, db) for d in awaiting][:8],
        "open_incidents": [_incident(i) for i in db.scalars(select(Incident).where(Incident.status != "closed")
                                                            .order_by(Incident.created_at.desc()))][:5],
        "freshness": S.data_freshness(db),
        "since_yesterday": queue.history(db, 2),
    }


# ------------------------------------------------------------------ suppliers

@app.get("/api/suppliers", response_model=list[SC.SupplierRow])
def suppliers(q: Optional[str] = None, db: Session = Depends(get_db), _=Depends(current_user)):
    """All suppliers (master data: hundreds at most). q: words that must each match the
    code, name, country, owner or a site code."""
    out = []
    t = S.today()
    latest_all = EV.latest_assessments(db)
    open_acts = EV.open_actions_by_supplier(db)
    query = select(Supplier).order_by(Supplier.name)
    query = P.search(query, q, Supplier.code, Supplier.name, Supplier.country, Supplier.owner,
                     also=lambda w: Supplier.id.in_(select(SupplierSite.supplier_id)
                                                    .where(P.contains(SupplierSite.code, w))))
    for s in db.scalars(query):
        site_ids = [x.id for x in s.sites]
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.site_id.in_(site_ids))).all() if site_ids else []
        latest = latest_all.get(s.id)
        m = S.site_metrics(db, site_ids, early_days=s.otd_early_days, late_days=s.otd_late_days)["current"] \
            if site_ids else {}
        out.append({**row(s, "id", "code", "name", "country", "status", "owner"),
                    "sites": [x.code for x in s.sites], "approved_sources": len(srcs),
                    "critical_parts": len({x.part_id for x in srcs if x.part.criticality == "A"}),
                    "assessed_risk": latest.assessed_risk if latest else None,
                    "evidence_confidence": latest.evidence_confidence if latest else None,
                    "suggested_risk": latest.suggested_risk if latest else None,
                    "overridden": bool(latest and latest.suggested_risk and latest.suggested_risk != latest.assessed_risk),
                    **EV.review_status(latest, t),
                    "otd_pct": m.get("otd_pct"), "otd_request_pct": m.get("otd_request_pct"), "dpm": m.get("dpm"),
                    "open_actions": open_acts.get(s.id, 0), "compliance": EV.compliance(s, t)})
    return out


@app.get("/api/suppliers/{sid}")
def supplier_profile(sid: int, window_days: int = 90, db: Session = Depends(get_db), _=Depends(current_user)):
    s = db.get(Supplier, sid) or _404("supplier")
    t = S.today()
    sites = []
    for site in s.sites:
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.site_id == site.id)).all()
        ev = db.scalars(select(QualificationEvidence).where(QualificationEvidence.site_id == site.id)).all()
        sites.append({
            **row(site, "id", "code", "name", "city", "country", "status"),
            "approved_parts": [{"source_id": x.id, "part_id": x.part_id, "part_number": x.part.part_number,
                                "plant_code": x.plant.code, "plant_id": x.plant_id, "role": x.role, "approval_status": x.approval_status,
                                "approved_revision": x.approved_revision, "criticality": x.part.criticality,
                                "incomplete": S._incomplete_fields(x)} for x in srcs],
            "evidence": [{**row(e, "id", "evidence_type", "reference", "revision", "issued_date", "expiry_date", "status"),
                          "part_number": db.get(Part, e.part_id).part_number if e.part_id else None,
                          "days_to_expiry": (e.expiry_date - t).days if e.expiry_date else None} for e in ev],
            "metrics": S.site_metrics(db, [site.id], window_days, early_days=s.otd_early_days,
                                      late_days=s.otd_late_days),
        })
    latest = EV.latest_assessments(db).get(sid)
    return {
        **row(s, "id", "code", "name", "country", "status", "owner", "otd_early_days", "otd_late_days"),
        "sites": sites,
        "compliance": EV.compliance(s, t),
        "review": EV.review_status(latest, t),
        "review_policy_days": EV.REVIEW_DAYS,
        "metrics": S.site_metrics(db, [x.id for x in s.sites], window_days, early_days=s.otd_early_days,
                                  late_days=s.otd_late_days) if s.sites else None,
        "assessments": [_assessment(a, db) for a in db.scalars(select(Assessment).where(
            Assessment.supplier_id == sid).order_by(Assessment.assessed_on.desc()))],
        "status_decisions": [_status_dec(d, db) for d in db.scalars(select(SupplierStatusDecision).where(
            SupplierStatusDecision.supplier_id == sid).order_by(SupplierStatusDecision.created_at.desc()))],
        "actions": [EV.action_out(a, db, t) for a in db.scalars(
            select(Action).where(Action.supplier_id == sid)
            .order_by((Action.status != "open"), Action.due_date.is_(None), Action.due_date, Action.id))],
        "history": _supplier_history(db, sid),
        "tier2": [CH.tier2_out(x) for site in s.sites for x in CH.tier2_for_site(db, site.id)],
        "financial": SG.supplier_financial(db, sid),
        "corrective_actions": [QL.car_out(db, c) for c in db.scalars(
            select(CorrectiveAction).where(CorrectiveAction.supplier_id == sid)
            .order_by(CorrectiveAction.stage.in_(("closed", "cancelled")), CorrectiveAction.issued_on.desc()))],
        "containments": [QL.containment_out(db, c) for c in db.scalars(
            select(Containment).join(SupplierSite, SupplierSite.id == Containment.site_id)
            .where(SupplierSite.supplier_id == sid).order_by(Containment.status == "closed",
                                                              Containment.created_at.desc()).limit(20))],
    }


def _supplier_history(db, sid):
    rows = db.scalars(select(AuditLog).where(AuditLog.entity.in_(["supplier", "assessment", "supplier_status",
                                                                    "approved_source", "action"]))
                      .order_by(AuditLog.at.desc())).all()
    return [_audit(a) for a in rows if (a.details or {}).get("supplier_id") == sid]


def _assessment(a: Assessment, db):
    site = db.get(SupplierSite, a.site_id) if a.site_id else None
    return {**row(a, "id", "supplier_id", "site_id", "assessed_on", "dimensions", "assessed_risk",
                  "evidence_confidence", "summary", "assessor", "created_at", "suggested_risk", "risk_score",
                  "override_reason"),
            "overridden": bool(a.suggested_risk and a.suggested_risk != a.assessed_risk),
            "next_review_due": EV.review_due(a).isoformat(), "review_date_set": a.next_review_due is not None,
            "site_code": site.code if site else None, "supplier_name": db.get(Supplier, a.supplier_id).name}


def _status_dec(d, db):
    return {**row(d, "id", "decision", "scope", "effective_from", "effective_to", "rationale", "decided_by",
                  "created_at", "site_id", "part_id"),
            "site_code": db.get(SupplierSite, d.site_id).code if d.site_id else None,
            "part_number": db.get(Part, d.part_id).part_number if d.part_id else None}


class SupplierPatch(BaseModel):
    otd_early_days: Optional[int] = Field(default=None, ge=0, le=30)  # null = no early limit
    otd_late_days: Optional[int] = Field(default=None, ge=0, le=30)


@app.patch("/api/suppliers/{sid}")
def edit_supplier(sid: int, body: SupplierPatch, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    """The buyer's on-time tolerance window. Only fields sent are changed."""
    s = db.get(Supplier, sid) or _404("supplier")
    changes = {}
    for k in body.model_fields_set:
        new = getattr(body, k)
        if k == "otd_late_days" and new is None:
            raise HTTPException(422, "otd_late_days: give a number of days (0 = no lateness allowed)")
        if getattr(s, k) != new:
            changes[k] = {"from": getattr(s, k), "to": new}
            setattr(s, k, new)
    if changes:
        S.audit(db, user.username, "update", "supplier", sid, {"supplier_id": sid, "changes": changes})
    db.commit()
    return {**row(s, "id", "otd_early_days", "otd_late_days"), "changed": list(changes)}


class StatusDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approved|restricted|hold)$")
    site_id: Optional[int] = None
    part_id: Optional[int] = None
    scope: str = ""
    effective_from: date
    effective_to: Optional[date] = None
    rationale: str = Field(min_length=5)


@app.post("/api/suppliers/{sid}/status-decisions")
def add_status_decision(sid: int, body: StatusDecisionIn, db: Session = Depends(get_db),
                        user: User = Depends(require("approver"))):
    s = db.get(Supplier, sid) or _404("supplier")
    d = SupplierStatusDecision(supplier_id=sid, decided_by=user.username, **body.model_dump())
    db.add(d)
    old = s.status
    if body.site_id is None and body.part_id is None:
        s.status = body.decision
    elif body.site_id and body.part_id is None:
        db.get(SupplierSite, body.site_id).status = body.decision
    db.flush()
    S.audit(db, user.username, "status_decision", "supplier_status", d.id,
            {"supplier_id": sid, "decision": body.decision, "previous_supplier_status": old,
             "scope": body.scope, "rationale": body.rationale})
    db.commit()
    return _status_dec(d, db)


# ------------------------------------------------------------------ assessments

DIMENSIONS = ["operational", "quality", "concentration", "financial", "compliance", "cybersecurity", "continuity"]


@app.get("/api/assessments")
def assessments(db: Session = Depends(get_db), _=Depends(current_user)):
    return {"dimensions": DIMENSIONS, "weights": EV.WEIGHTS, "review_days": EV.REVIEW_DAYS,
            "items": [_assessment(a, db) for a in db.scalars(select(Assessment).order_by(Assessment.assessed_on.desc()))]}


class AssessmentIn(BaseModel):
    supplier_id: int
    site_id: Optional[int] = None
    assessed_on: date
    dimensions: dict
    assessed_risk: str = Field(pattern="^(low|medium|high|critical)$")
    evidence_confidence: str = Field(pattern="^(low|medium|high)$")
    summary: str = ""
    override_reason: Optional[str] = None   # required when assessed_risk differs from the suggestion
    next_review_due: Optional[date] = None  # default: the policy date for the final risk; may only be earlier


def _check_dims(dims: dict):
    missing = [d for d in DIMENSIONS if d not in dims]
    if missing:
        raise HTTPException(422, f"missing dimensions: {', '.join(missing)}")
    for k, v in dims.items():
        if k not in DIMENSIONS:
            raise HTTPException(422, f"unknown dimension: {k}")
        try:
            ok = isinstance(v, dict) and 1 <= int(v.get("score", 0)) <= 5
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise HTTPException(422, f"{k}: score must be 1-5")


class SuggestIn(BaseModel):
    dimensions: dict


@app.post("/api/assessments/suggest")
def suggest_assessment(body: SuggestIn, _=Depends(current_user)):
    """The suggested overall risk for these scores, with how it was reached. Saves nothing."""
    _check_dims(body.dimensions)
    return EV.suggest_risk(body.dimensions)


@app.post("/api/assessments")
def create_assessment(body: AssessmentIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    _check_dims(body.dimensions)
    db.get(Supplier, body.supplier_id) or _404("supplier")
    sug = EV.suggest_risk(body.dimensions)
    reason = (body.override_reason or "").strip()
    overridden = body.assessed_risk != sug["suggested_risk"]
    if overridden and len(reason) < 10:
        raise HTTPException(422, f"The final risk ({body.assessed_risk}) differs from the suggested risk "
                                 f"({sug['suggested_risk']}): give a reason of at least 10 characters.")
    policy = EV.policy_review_due(body.assessed_on, body.assessed_risk)
    due = body.next_review_due or policy
    if due <= body.assessed_on or due > policy:
        raise HTTPException(422, f"Next review must be after the assessment date and no later than {policy} "
                                 f"({body.assessed_risk} risk: every {EV.REVIEW_DAYS[body.assessed_risk]} days).")
    prev = EV.latest_assessments(db).get(body.supplier_id)
    a = Assessment(assessor=user.username, **body.model_dump(exclude={"override_reason", "next_review_due"}),
                   suggested_risk=sug["suggested_risk"], risk_score=sug["score"],
                   override_reason=reason if overridden else None, next_review_due=due)
    db.add(a)
    db.flush()
    S.audit(db, user.username, "create", "assessment", a.id,
            {"supplier_id": body.supplier_id, "assessed_risk": body.assessed_risk,
             "suggested_risk": sug["suggested_risk"], "risk_score": sug["score"],
             "override_reason": a.override_reason,
             "previous_risk": prev.assessed_risk if prev else None,
             "evidence_confidence": body.evidence_confidence, "next_review_due": due.isoformat()})
    EV.sync_actions(db, S.today())  # closes the reassessment / first-assessment action it answers
    db.commit()
    return _assessment(a, db)


# ------------------------------------------------------------------ actions

@app.get("/api/actions", response_model=SC.ActionPage)
def list_actions(status: str = "open", owner: Optional[str] = None, source: Optional[str] = None,
                 supplier_id: Optional[int] = None, overdue: bool = False, q: Optional[str] = None,
                 limit: int = P.DEFAULT_LIMIT, offset: int = 0,
                 db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Paged. status: open (default), done or all. q searches the title and supplier name.
    Open actions come soonest-due first; done ones most recently closed first."""
    t = S.today()
    query = select(Action).outerjoin(Supplier, Supplier.id == Action.supplier_id)
    if status != "all":
        query = query.where(Action.status == status)
    if owner:
        query = query.where(Action.owner == owner)
    if source:
        query = query.where(Action.source == source)
    if supplier_id:
        query = query.where(Action.supplier_id == supplier_id)
    if overdue:
        query = query.where(Action.status == "open", Action.due_date < t)
    query = P.search(query, q, Action.title, Supplier.name, Action.owner)
    if status == "done":
        query = query.order_by(Action.closed_at.is_(None), Action.closed_at.desc(), Action.id.desc())
    else:
        query = query.order_by(Action.due_date.is_(None), Action.due_date, Action.id)
    allopen = db.scalars(select(Action).where(Action.status == "open")).all()
    late = [a for a in allopen if a.due_date and a.due_date < t]
    counts = {"open": len(allopen), "overdue": len(late),
              "auto": sum(1 for a in allopen if (a.source or "manual") != "manual"),
              "mine": sum(1 for a in allopen if a.owner == user.username),
              "mine_overdue": sum(1 for a in late if a.owner == user.username)}
    users = [u.username for u in db.scalars(select(User).where(User.role != "viewer").order_by(User.username))]
    return P.page(db, query, limit, offset, lambda a: EV.action_out(a, db, t), counts=counts, users=users)


class ActionIn(BaseModel):
    supplier_id: int
    site_id: Optional[int] = None
    title: str = Field(min_length=5, max_length=200)
    owner: str
    due_date: date


def _real_user(db, username: str):
    if not db.scalars(select(User).where(User.username == username)).first():
        raise HTTPException(400, f"unknown user: {username}")


@app.post("/api/actions")
def create_action(body: ActionIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    db.get(Supplier, body.supplier_id) or _404("supplier")
    if body.site_id:
        site = db.get(SupplierSite, body.site_id) or _404("site")
        if site.supplier_id != body.supplier_id:
            raise HTTPException(400, "site belongs to another supplier")
    _real_user(db, body.owner)
    a = Action(**body.model_dump(), source="manual", created_by=user.username, created_at=utcnow(), status="open")
    db.add(a)
    db.flush()
    S.audit(db, user.username, "create", "action", a.id, {"supplier_id": body.supplier_id, "title": body.title,
                                                         "owner": body.owner, "due_date": body.due_date.isoformat()})
    db.commit()
    return EV.action_out(a, db, S.today())


class ActionUpdateIn(BaseModel):
    note: str = ""
    owner: Optional[str] = None
    due_date: Optional[date] = None


@app.post("/api/actions/{aid}/{verb}")
def update_action(aid: int, verb: str, body: ActionUpdateIn, db: Session = Depends(get_db),
                  user: User = Depends(require("analyst"))):
    a = db.get(Action, aid) or _404("action")
    if a.status != "open":
        raise HTTPException(409, f"action is {a.status}")
    details: dict = {"supplier_id": a.supplier_id, "title": a.title}
    if verb == "complete" and a.source == "corrective_action":
        raise HTTPException(409, "this action closes itself when the corrective action moves to its next stage")
    if verb == "complete":
        if len(body.note.strip()) < 3:
            raise HTTPException(400, "say what was done (a short note)")
        a.status, a.closed_by, a.closed_at, a.close_note = "done", user.username, utcnow(), body.note.strip()
        details["note"] = a.close_note
    elif verb == "assign":
        if not body.owner:
            raise HTTPException(400, "owner required")
        _real_user(db, body.owner)
        details.update(owner={"from": a.owner, "to": body.owner})
        a.owner = body.owner
    elif verb == "reschedule":
        if not body.due_date or len(body.note.strip()) < 3:
            raise HTTPException(400, "a new due date and a reason are required")
        details.update(due_date={"from": a.due_date.isoformat() if a.due_date else None,
                                 "to": body.due_date.isoformat()}, note=body.note.strip())
        a.due_date = body.due_date
    else:
        _404("action verb")
    S.audit(db, user.username, verb, "action", aid, details)
    db.commit()
    return EV.action_out(a, db, S.today())


# ------------------------------------------------------------------ parts & sources

class PartPatch(BaseModel):
    shortage_cost_per_unit_day: Optional[float] = Field(default=None, ge=0)


@app.patch("/api/parts/{pid}")
def edit_part(pid: int, body: PartPatch, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    """Planning attributes only; master data still comes from imports."""
    p = db.get(Part, pid) or _404("part")
    before = p.shortage_cost_per_unit_day
    p.shortage_cost_per_unit_day = body.shortage_cost_per_unit_day
    S.audit(db, user.username, "update", "part", pid,
            {"changes": {"shortage_cost_per_unit_day": [before, body.shortage_cost_per_unit_day]}})
    db.commit()
    return row(p, "id", "part_number", "shortage_cost_per_unit_day")


@app.get("/api/parts", response_model=list[SC.PartRow])
def parts(q: Optional[str] = None, db: Session = Depends(get_db), _=Depends(current_user)):
    """All parts. q: words that must each match the part number, description or revision."""
    out = []
    query = P.search(select(Part).order_by(Part.part_number), q, Part.part_number, Part.description,
                     Part.current_revision, Part.criticality)
    for p in db.scalars(query):
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == p.id)).all()
        by_plant = {}
        for s in srcs:
            by_plant.setdefault(s.plant.code, []).append({"site_code": s.site.code, "role": s.role,
                                                          "approval_status": s.approval_status,
                                                          "incomplete": S._incomplete_fields(s)})
        out.append({**row(p, "id", "part_number", "description", "uom", "criticality", "current_revision"),
                    "sources_by_plant": by_plant})
    return out


@app.get("/api/parts/{pid}")
def part_detail(pid: int, plant_id: int, horizon: int = 28, db: Session = Depends(get_db), _=Depends(current_user)):
    p = db.get(Part, pid) or _404("part")
    plant = db.get(Plant, plant_id) or _404("plant")
    t = S.today()
    fr = S.gather_inputs(db, pid, plant_id, t, horizon)
    proj = S.E.project("Current plan", t, horizon, fr["opening_usable"] or 0, S._demand(fr), S._receipts(fr["receipts"]),
                       fr["notes"])
    srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == pid,
                                                   ApprovedSource.plant_id == plant_id)).all()
    pos = db.scalars(select(POLine).where(POLine.part_id == pid, POLine.plant_id == plant_id)).all()
    inv = S.latest_inventory(db, pid, plant_id)
    return {
        "part": row(p, "id", "part_number", "description", "uom", "criticality", "current_revision", "uom_conversions",
                    "shortage_cost_per_unit_day"),
        "lots": [row(x, "id", "lot_number", "qty", "status", "hold_reason", "expected_release_date", "as_of")
                 for x in S.held_lots(db, pid, plant_id)],
        "plant": row(plant, "id", "code", "name", "inspection_days"),
        "inventory": row(inv, "as_of", "usable_qty", "quarantined_qty", "imported_at") if inv else None,
        "sources": [_source(s, db) for s in srcs],
        "po_lines": [S._po_dict(x) | {"history": [{"commit_date": iso(h.commit_date), "recorded_at": iso(h.recorded_at)}
                                                  for h in db.scalars(select(POCommitHistory).where(
                                                      POCommitHistory.po_line_id == x.id).order_by(POCommitHistory.recorded_at))]}
                     for x in pos],
        "projection": proj.to_dict(), "input_flags": fr["flags"],
        "confidence": S.E.confidence([S.E.InputFlag(**f) for f in fr["flags"]]),
        "backup_readiness": S.backup_readiness_for(db, pid, plant_id, horizon=horizon),
        "demand_history": _demand_history(db, pid, plant_id),
        "exceptions": [e for e in queue.list_items(db, "all") if e["part_id"] == pid and e["plant_id"] == plant_id
                       and e["status"] != "cleared"],
        "chain": {"exposure": CH.exposure(db, pid, plant_id, t),
                  "downstream": CH.downstream(db, pid, plant_id, proj.peak_backlog, proj.first_shortage_date),
                  "tier2": [CH.tier2_out(x) for s in srcs for x in CH.tier2_for_site(db, s.site_id)
                            if x.part_id in (None, pid)]},
        "commodities": SG.part_commodity_exposure(db, t, part_id=pid),
        "containments": [QL.containment_out(db, c) for c in db.scalars(
            select(Containment).where(Containment.part_id == pid, Containment.status != "closed")
            .order_by(Containment.created_at.desc()))
            if any(x.plant_id == plant_id for x in c.lots)],
    }


def _demand_history(db: Session, pid: int, plant_id: int, limit: int = 60) -> list[dict]:
    """Changes to the demand schedule after it was first loaded: quantity edits and added dates."""
    rows = db.scalars(select(DemandHistory).where(DemandHistory.part_id == pid, DemandHistory.plant_id == plant_id)
                      .order_by(DemandHistory.id)).all()
    if not rows:
        return []
    first_batch = rows[0].import_batch_id
    changes = [h for h in rows if h.old_qty is not None or h.import_batch_id != first_batch]
    return [{"demand_date": iso(h.demand_date), "old_qty": h.old_qty, "new_qty": h.new_qty,
             "delta": h.new_qty - (h.old_qty or 0), "recorded_at": iso(h.recorded_at), "batch_id": h.import_batch_id}
            for h in reversed(changes[-limit:])]


def _source(s: ApprovedSource, db):
    available, allocs, note = S.pool_capacity_available(db, s.pool)
    return {**row(s, "id", "role", "approval_status", "approved_revision", "unit_price", "premium_per_unit",
                  "activation_days", "production_days", "transit_days", "tooling_status", "tooling_lead_days",
                  "requalification_days", "freight_cost", "buyer", "verified_fields", "capacity_pool_id",
                  "min_order_qty", "order_multiple"),
            "site_code": s.site.code, "site_name": s.site.name, "supplier": s.site.supplier.name,
            "supplier_id": s.site.supplier_id,
            "pool": ({"code": s.pool.code, "capacity_units": s.pool.capacity_units, "period_days": s.pool.period_days,
                      "allocation_known": s.pool.allocation_known, "verified": s.pool.verified,
                      "available": available, "allocations": allocs, "note": note} if s.pool else None),
            "incomplete": S._incomplete_fields(s),
            "closures": S.site_closures(db, s.site_id, S.today(), S.today() + timedelta(days=120))}


@app.get("/api/sources")
def sources(db: Session = Depends(get_db), _=Depends(current_user)):
    return [_source(s, db) | {"part_number": s.part.part_number, "part_id": s.part_id, "plant_code": s.plant.code,
                              "plant_id": s.plant_id, "criticality": s.part.criticality}
            for s in db.scalars(select(ApprovedSource))]


SOURCE_EDITABLE = {"approval_status", "approved_revision", "unit_price", "premium_per_unit", "activation_days",
                   "production_days", "transit_days", "tooling_status", "tooling_lead_days", "requalification_days",
                   "freight_cost", "buyer", "verified_fields", "min_order_qty", "order_multiple"}


@app.patch("/api/sources/{sid}")
def edit_source(sid: int, body: dict, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    s = db.get(ApprovedSource, sid) or _404("source")
    bad = set(body) - SOURCE_EDITABLE
    if bad:
        raise HTTPException(422, f"not editable: {', '.join(sorted(bad))}")
    if "approval_status" in body and user.role != "approver" and body["approval_status"] != s.approval_status:
        raise HTTPException(403, "changing approval status needs approver permission")
    changes = {}
    for k, v in body.items():
        if getattr(s, k) != v:
            changes[k] = [getattr(s, k), v]
            setattr(s, k, v)
    if changes:
        S.audit(db, user.username, "update", "approved_source", sid,
                {"supplier_id": s.site.supplier_id, "part": s.part.part_number, "plant": s.plant.code,
                 "site": s.site.code, "changes": changes})
    db.commit()
    queue.refresh(db, "source_edit", user.username)
    return _source(s, db)


@app.get("/api/backup-readiness")
def backup_readiness(part_id: int, plant_id: int, source_id: Optional[int] = None, horizon: int = 28,
                     db: Session = Depends(get_db), _=Depends(current_user)):
    return S.backup_readiness_for(db, part_id, plant_id, source_id, horizon)


@app.get("/api/backup-readiness/critical")
def backup_readiness_all(horizon: int = 28, db: Session = Depends(get_db), _=Depends(current_user)):
    out = []
    combos = {(s.part_id, s.plant_id) for s in db.scalars(select(ApprovedSource)) if s.part.criticality == "A"}
    for pid, plid in sorted(combos):
        r = S.backup_readiness_for(db, pid, plid, horizon=horizon)
        for b in r.get("backups") or [None]:
            out.append({k: r[k] for k in ("part_id", "part_number", "plant_id", "plant_code", "primary_site",
                                           "opening_usable")} |
                       ({k: b[k] for k in ("site_code", "status", "first_uncovered_date", "first_uncovered_day",
                                            "earliest_backup_usable_date", "earliest_backup_usable_day",
                                            "uncovered_days", "gating_constraint", "units_short_before_backup",
                                            "time_to_survive_days", "time_to_recover_days", "compliance_blocked")}
                        if b else {"status": "no backup", "site_code": None}))
    return out


# ------------------------------------------------------------------ incidents & scenarios

class ExtraSiteIn(BaseModel):
    site_id: int
    expected_restart_date: Optional[date] = None
    restart_to_ship_days: int = Field(default=2, ge=0)
    capacity_pct: float = Field(default=0, ge=0, lt=100)


class IncidentIn(BaseModel):
    site_id: int
    incident_type: str = "site_outage"
    title: str = Field(min_length=3)
    start_date: date
    expected_restart_date: Optional[date] = None
    restart_to_ship_days: int = Field(default=2, ge=0)
    capacity_pct: float = Field(default=0, ge=0, lt=100)  # partial outage: % of normal output still shipped
    notes: str = ""
    extra_sites: list[ExtraSiteIn] = Field(default_factory=list, max_length=20)


def _set_extra_sites(db, i: Incident, sites: list[ExtraSiteIn], start: date):
    seen = {i.site_id}
    rows = []
    for x in sites:
        db.get(SupplierSite, x.site_id) or _404("site")
        if x.site_id in seen:
            raise HTTPException(422, "each site can be listed once per incident")
        if x.expected_restart_date and x.expected_restart_date < start:
            raise HTTPException(422, "a site's expected restart is before the incident start")
        seen.add(x.site_id)
        rows.append(IncidentSite(site_id=x.site_id, expected_restart_date=x.expected_restart_date,
                                 restart_to_ship_days=x.restart_to_ship_days, capacity_pct=x.capacity_pct))
    i.extra_sites = rows


INCIDENT_SORTS = {"id": Incident.id, "title": Incident.title, "start_date": Incident.start_date,
                  "expected_restart_date": Incident.expected_restart_date, "status": Incident.status,
                  "created_by": Incident.created_by}


@app.get("/api/incidents", response_model=SC.IncidentPage)
def incidents(q: Optional[str] = None, status: Optional[str] = None, sort: str = "-id",
              limit: int = P.DEFAULT_LIMIT, offset: int = 0,
              db: Session = Depends(get_db), _=Depends(current_user)):
    """Paged, newest first by default. q searches the title, notes, site code and supplier.
    sort: a column name, prefixed with - for descending."""
    col = INCIDENT_SORTS.get(sort.lstrip("-"))
    if col is None:
        raise HTTPException(422, f"sort must be one of: {', '.join(INCIDENT_SORTS)}")
    query = select(Incident).join(SupplierSite, SupplierSite.id == Incident.site_id) \
        .join(Supplier, Supplier.id == SupplierSite.supplier_id)
    if status:
        query = query.where(Incident.status == status)
    query = P.search(query, q, Incident.title, Incident.notes, SupplierSite.code, Supplier.name, Incident.id)
    query = query.order_by(col.desc() if sort.startswith("-") else col, Incident.id.desc())
    counts = dict(db.execute(select(Incident.status, func.count()).group_by(Incident.status)).all())
    return P.page(db, query, limit, offset, _incident, counts=counts)


def _incident(i: Incident):
    first = {"site_id": i.site_id, "site_code": i.site.code, "site_name": i.site.name, "supplier": i.site.supplier.name,
             "expected_restart_date": iso(i.expected_restart_date), "restart_to_ship_days": i.restart_to_ship_days,
             "capacity_pct": i.capacity_pct or 0}
    more = [{"site_id": x.site_id, "site_code": x.site.code, "site_name": x.site.name, "supplier": x.site.supplier.name,
             "expected_restart_date": iso(x.expected_restart_date), "restart_to_ship_days": x.restart_to_ship_days,
             "capacity_pct": x.capacity_pct or 0} for x in i.extra_sites]
    return {**row(i, "id", "site_id", "incident_type", "title", "start_date", "expected_restart_date",
                  "restart_to_ship_days", "capacity_pct", "notes", "status", "created_by", "created_at"),
            "site_code": i.site.code, "site_name": i.site.name, "supplier": i.site.supplier.name,
            "sites": [first] + more}


@app.post("/api/incidents")
def create_incident(body: IncidentIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    db.get(SupplierSite, body.site_id) or _404("site")
    if body.expected_restart_date and body.expected_restart_date < body.start_date:
        raise HTTPException(422, "expected restart is before outage start")
    i = Incident(created_by=user.username, **body.model_dump(exclude={"extra_sites"}))
    _set_extra_sites(db, i, body.extra_sites, body.start_date)
    db.add(i)
    db.flush()
    S.audit(db, user.username, "create", "incident", i.id, body.model_dump(mode="json"))
    db.commit()
    return _incident(i)


@app.patch("/api/incidents/{iid}")
def update_incident(iid: int, body: dict, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    i = db.get(Incident, iid) or _404("incident")
    allowed = {"status", "expected_restart_date", "notes", "restart_to_ship_days", "capacity_pct", "extra_sites"}
    changes = {}
    for k, v in body.items():
        if k == "extra_sites":
            try:
                sites = [ExtraSiteIn(**x) for x in v]
            except Exception as e:  # noqa: BLE001
                raise HTTPException(422, f"extra_sites: {e}")
            before = [x["site_code"] for x in _incident(i)["sites"][1:]]
            _set_extra_sites(db, i, sites, i.start_date)
            db.flush()
            changes[k] = [before, [db.get(SupplierSite, x.site_id).code for x in sites]]
            continue
        if k == "capacity_pct" and (not isinstance(v, (int, float)) or not 0 <= v < 100):
            raise HTTPException(422, "capacity_pct must be 0 (fully down) up to 99")
        if k not in allowed:
            raise HTTPException(422, f"not editable: {k}")
        if k == "expected_restart_date" and v:
            v = date.fromisoformat(v)
        if getattr(i, k) != v:
            changes[k] = [iso(getattr(i, k)) if isinstance(getattr(i, k), date) else getattr(i, k),
                          iso(v) if isinstance(v, date) else v]
            setattr(i, k, v)
            if k == "status":
                i.closed_at = utcnow() if v == "closed" else None
    S.audit(db, user.username, "update", "incident", iid, {"changes": changes})
    db.commit()
    return _incident(i)


@app.get("/api/incidents/{iid}")
def incident_detail(iid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    i = db.get(Incident, iid) or _404("incident")
    return {**_incident(i), "impact": S.incident_impact(db, i), "customer_impact": CH.incident_customer_impact(db, i),
            "scenarios": [_scenario_brief(s, db) for s in db.scalars(
                select(Scenario).where(Scenario.incident_id == iid).order_by(Scenario.created_at.desc()))],
            "decisions": [_decision(d, db) for d in db.scalars(
                select(Decision).where(Decision.incident_id == iid).order_by(Decision.created_at.desc()))]}


class ScenarioIn(BaseModel):
    part_id: int
    plant_id: int
    horizon_days: int = Field(default=14, ge=1, le=120)
    start_date: Optional[date] = None
    alternate_source_id: Optional[int] = None
    requested_qty: Optional[float] = None
    arrival_date: Optional[date] = None
    restored_receipts: list[dict] = []
    reschedule_blocked_to_recovery: bool = False
    # Combined responses: [{type: alternate|transfer|expedite|lot_release, ...}] - see services._freeze_response
    responses: list[dict] = Field(default_factory=list, max_length=8)
    shortage_cost_per_unit_day: Optional[float] = Field(default=None, ge=0)


def _compute(db, i: Incident, body: ScenarioIn, strict: bool):
    """Shared by preview (nothing saved) and run (saved). Preview ignores restores
    that have no reason yet instead of rejecting them."""
    restores = []
    for r in body.restored_receipts:
        if (r.get("reason") or "").strip():
            restores.append(r)
        elif strict:
            raise HTTPException(422, f"restoring {r.get('ref')} needs a recorded reason")
    req = body.model_dump(mode="json")
    req["restored_receipts"] = restores
    try:
        needs_default = (req.get("alternate_source_id") and not req.get("requested_qty")) or any(
            r.get("type") in ("alternate", "transfer") and not r.get("qty") for r in req["responses"])
        if needs_default:
            # default quantity = the outage's ending backlog
            fr0 = S.freeze_outage_scenario(db, i, body.part_id, body.plant_id,
                                           {**req, "alternate_source_id": None, "responses": []})
            gap = S.compute_outage_scenario(fr0)["outage"]["ending_backlog"]
            if req.get("alternate_source_id") and not req.get("requested_qty"):
                req["requested_qty"] = gap
            req["responses"] = [{**r, "qty": gap} if r.get("type") in ("alternate", "transfer") and not r.get("qty") else r
                                for r in req["responses"]]
        frozen = S.freeze_outage_scenario(db, i, body.part_id, body.plant_id, req)
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(422, f"scenario request: {e}")
    return req, frozen, S.compute_outage_scenario(frozen)


@app.post("/api/incidents/{iid}/scenarios/preview")
def preview_scenario(iid: int, body: ScenarioIn, db: Session = Depends(get_db), _=Depends(current_user)):
    """Live what-if: computes the comparison without saving anything (any role)."""
    i = db.get(Incident, iid) or _404("incident")
    req, frozen, results = _compute(db, i, body, strict=False)
    part, plant = db.get(Part, body.part_id), db.get(Plant, body.plant_id)
    return {"id": None, "preview": True, "part_id": body.part_id, "plant_id": body.plant_id,
            "part_number": part.part_number, "plant_code": plant.code, "request": req, "inputs": frozen,
            "results": results}


@app.post("/api/incidents/{iid}/scenarios")
def run_scenario(iid: int, body: ScenarioIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    i = db.get(Incident, iid) or _404("incident")
    req, frozen, results = _compute(db, i, body, strict=True)
    sc = Scenario(incident_id=iid, part_id=body.part_id, plant_id=body.plant_id, request=req,
                  frozen_inputs=frozen, results=results, created_by=user.username)
    db.add(sc)
    db.flush()
    S.audit(db, user.username, "run", "scenario", sc.id, {"incident_id": iid, "request": req})
    db.commit()
    return _scenario(sc, db)


def _scenario_brief(s: Scenario, db):
    r = s.results
    return {"id": s.id, "part_number": db.get(Part, s.part_id).part_number, "plant_code": db.get(Plant, s.plant_id).code,
            "part_id": s.part_id, "plant_id": s.plant_id,
            "created_by": s.created_by, "created_at": iso(s.created_at), "horizon_days": s.frozen_inputs["horizon_days"],
            "outage_first_shortage": r["outage"]["first_shortage_date"], "outage_backlog": r["outage"]["ending_backlog"],
            "alternate_backlog": (r.get("alternate") or {}).get("ending_backlog"),
            "plan_backlog": (r.get("plan") or {}).get("ending_backlog"),
            "responses": [x.get("label") for x in r.get("responses", [])],
            "best": (r.get("costs") or {}).get("best"),
            "confidence": r["confidence"]["level"]}


def _scenario(s: Scenario, db):
    return {**_scenario_brief(s, db), "request": s.request, "inputs": s.frozen_inputs, "results": s.results}


@app.get("/api/scenarios/{sid}")
def get_scenario(sid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    return _scenario(db.get(Scenario, sid) or _404("scenario"), db)


@app.post("/api/scenarios/{sid}/reproduce")
def reproduce(sid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    """Re-run the engine on the frozen inputs and confirm the stored result."""
    s = db.get(Scenario, sid) or _404("scenario")
    again = S.compute_outage_scenario(s.frozen_inputs)
    return {"scenario_id": sid, "identical": again == s.results,
            "outage_backlog": again["outage"]["ending_backlog"],
            "alternate_backlog": (again.get("alternate") or {}).get("ending_backlog")}


# ------------------------------------------------------------------ decisions

class DecisionIn(BaseModel):
    incident_id: Optional[int] = None
    scenario_id: Optional[int] = None
    part_id: int
    plant_id: int
    option: str = Field(pattern="^(alternate_source|expedite|transfer|accept_shortage|buffer_build|other)$")
    rationale: str = Field(min_length=5)
    owner: str
    due_date: date
    allocated_qty: Optional[float] = None
    estimated_cost: Optional[float] = None
    # Which response of the scenario this decision carries out: "r0", "r1"... (on its own)
    # or "plan:0", "plan:1"... (as part of the combined plan, sized with shared pools).
    response_key: Optional[str] = None


OPTION_FOR = {"alternate": "alternate_source", "transfer": "transfer", "expedite": "expedite", "lot_release": "other"}


def _decision(d: Decision, db):
    src = db.get(ApprovedSource, d.source_id) if d.source_id else None
    return {**row(d, "id", "incident_id", "scenario_id", "part_id", "plant_id", "option", "source_id",
                  "capacity_pool_id", "allocated_qty", "estimated_cost", "rationale", "owner", "due_date", "status",
                  "proposed_by", "approved_by", "approved_at", "completion_note", "completed_at", "verified_by",
                  "verified_at", "verification_note", "created_at", "details"),
            "part_number": db.get(Part, d.part_id).part_number, "plant_code": db.get(Plant, d.plant_id).code,
            "site_code": src.site.code if src else None,
            "overdue": d.status in ("proposed", "approved") and d.due_date < S.today(),
            "comment_count": TM.comment_counts(db, "decision", [d.id]).get(d.id, 0)}


def _impact(d: Decision, db) -> Optional[dict]:
    """What the decision's scenario said: peak shortage doing nothing, and with this response."""
    sc = db.get(Scenario, d.scenario_id) if d.scenario_id else None
    if sc is None:
        return None
    res = sc.results or {}
    out = {"scenario_id": sc.id, "without": (res.get("outage") or {}).get("peak_backlog"),
           "first_shortage_date": (res.get("outage") or {}).get("first_shortage_date"), "with": None, "label": None}
    key = (d.details or {}).get("response_key") or ""
    if key.startswith("r") and key[1:].isdigit():
        n = int(key[1:])
        resp = (res.get("responses") or [])
        if n < len(resp):
            out["with"], out["label"] = resp[n].get("peak_backlog"), resp[n].get("label")
    elif key.startswith("plan:") and res.get("plan"):
        out["with"], out["label"] = res["plan"].get("peak_backlog"), "combined plan"
    return out


def _card(d: Decision, db) -> dict:
    inc = db.get(Incident, d.incident_id) if d.incident_id else None
    return {**_decision(d, db), "incident_title": inc.title if inc else None, "impact": _impact(d, db)}


@app.get("/api/decisions/{did}")
def one_decision(did: int, db: Session = Depends(get_db), _=Depends(current_user)):
    return _card(db.get(Decision, did) or _404("decision"), db)


@app.get("/api/approvals")
def approvals(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """The phone-friendly list: for approvers, decisions to approve and closures to verify;
    for everyone else, their own decisions still in progress."""
    card = lambda d: _card(d, db)  # noqa: E731
    order = (Decision.due_date, Decision.id)
    if user.role == "approver":
        approve = db.scalars(select(Decision).where(Decision.status == "proposed").order_by(*order)).all()
        verify = db.scalars(select(Decision).where(Decision.status == "completed").order_by(*order)).all()
        return {"can_approve": True, "to_approve": [card(d) for d in approve], "to_verify": [card(d) for d in verify],
                "mine": []}
    mine = db.scalars(select(Decision).where(Decision.status.in_(("proposed", "approved", "completed")),
                                             (Decision.proposed_by == user.username) | (Decision.owner == user.username))
                      .order_by(*order)).all()
    return {"can_approve": False, "to_approve": [], "to_verify": [], "mine": [card(d) for d in mine]}


@app.get("/api/decisions", response_model=SC.DecisionPage)
def decisions(status: Optional[str] = None, q: Optional[str] = None, incident_id: Optional[int] = None,
              limit: int = P.DEFAULT_LIMIT, offset: int = 0,
              db: Session = Depends(get_db), _=Depends(current_user)):
    """Paged, newest first. q searches the part number, response type, owner, rationale and id."""
    query = select(Decision).join(Part, Part.id == Decision.part_id)
    if status:
        query = query.where(Decision.status == status)
    if incident_id:
        query = query.where(Decision.incident_id == incident_id)
    query = P.search(query, q, Part.part_number, Decision.option, Decision.owner, Decision.rationale, Decision.id)
    query = query.order_by(Decision.created_at.desc(), Decision.id.desc())
    counts = dict(db.execute(select(Decision.status, func.count()).group_by(Decision.status)).all())
    return P.page(db, query, limit, offset, lambda d: _decision(d, db), counts=counts)


@app.post("/api/decisions")
def propose_decision(body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    if not db.scalars(select(User).where(User.username == body.owner)).first():
        raise HTTPException(422, f"unknown owner {body.owner}")
    d = Decision(**body.model_dump(exclude={"allocated_qty", "estimated_cost", "response_key"}), proposed_by=user.username,
                 allocated_qty=body.allocated_qty or 0, estimated_cost=body.estimated_cost or 0)
    if body.scenario_id:
        sc = db.get(Scenario, body.scenario_id) or _404("scenario")
        if (sc.part_id, sc.plant_id) != (body.part_id, body.plant_id):
            raise HTTPException(422, "scenario is for a different part/plant")
        resps = S._responses(sc.frozen_inputs)
        key = body.response_key
        if key is None and body.option == "alternate_source":
            idx = next((n for n, r in enumerate(resps) if r["type"] == "alternate"), None)
            key = f"r{idx}" if idx is not None else None
        if key is not None:
            try:
                if key.startswith("plan:"):
                    n = int(key[5:])
                    info = (sc.results.get("plan") or {"parts": [sc.results["responses"][0]]})["parts"][n]
                else:
                    n = int(key[1:])
                    info = sc.results["responses"][n]
                spec = resps[n]
            except (ValueError, IndexError, KeyError, TypeError):
                raise HTTPException(422, f"scenario #{sc.id} has no response {key!r}")
            if "error" in info:
                raise HTTPException(422, f"that response cannot be carried out: {info['error']}")
            d.option = OPTION_FOR[spec["type"]]
            if spec["type"] == "alternate":
                d.source_id, d.capacity_pool_id = spec["source_id"], spec.get("pool_id")
            d.allocated_qty = body.allocated_qty if body.allocated_qty is not None else info["usable_qty"]
            d.estimated_cost = body.estimated_cost if body.estimated_cost is not None else info["cost_total"]
            d.details = {"response_key": key, "type": spec["type"], "label": info["label"],
                         "arrival_date": info.get("arrival_date"), "usable_qty": info["usable_qty"]}
    db.add(d)
    db.flush()
    S.audit(db, user.username, "propose", "decision", d.id, body.model_dump(mode="json")
            | {"allocated_qty": d.allocated_qty, "capacity_pool_id": d.capacity_pool_id})
    db.commit()
    return _decision(d, db)


class NoteIn(BaseModel):
    note: str = ""


def _transition(db, did, frm: tuple, to: str):
    d = db.get(Decision, did) or _404("decision")
    if d.status not in frm:
        raise HTTPException(409, f"decision is '{d.status}', expected one of {frm}")
    return d


@app.post("/api/decisions/{did}/approve")
def approve(did: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    d = _transition(db, did, ("proposed",), "approved")
    if d.capacity_pool_id and d.allocated_qty:
        pool = db.get(CapacityPool, d.capacity_pool_id)
        available, allocs, note = S.pool_capacity_available(db, pool, exclude_decision_id=d.id)
        if available is not None and d.allocated_qty > available:
            raise HTTPException(409, f"capacity pool {pool.code} has {available:g} units left after other plants' "
                                     f"allocations; this decision needs {d.allocated_qty:g}")
        if not pool.allocation_known and not body.note.strip():
            raise HTTPException(409, f"pool {pool.code} allocation data is incomplete; record a review note to approve")
    d.status, d.approved_by, d.approved_at = "approved", user.username, utcnow()
    S.audit(db, user.username, "approve", "decision", did, {"note": body.note})
    db.commit()
    return _decision(d, db)


@app.post("/api/decisions/{did}/reject")
def reject(did: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    d = _transition(db, did, ("proposed",), "rejected")
    if not body.note.strip():
        raise HTTPException(422, "a rejection needs a reason")
    d.status = "rejected"
    d.verification_note = body.note
    S.audit(db, user.username, "reject", "decision", did, {"note": body.note})
    db.commit()
    return _decision(d, db)


@app.post("/api/decisions/{did}/complete")
def complete(did: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    d = _transition(db, did, ("approved",), "completed")
    if not body.note.strip():
        raise HTTPException(422, "describe what was done")
    d.status, d.completion_note, d.completed_at = "completed", body.note, utcnow()
    S.audit(db, user.username, "complete", "decision", did, {"note": body.note})
    db.commit()
    return _decision(d, db)


@app.post("/api/decisions/{did}/verify")
def verify(did: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    d = _transition(db, did, ("completed",), "verified")
    if not body.note.strip():
        raise HTTPException(422, "record how closure was verified")
    d.status, d.verified_by, d.verified_at, d.verification_note = "verified", user.username, utcnow(), body.note
    S.audit(db, user.username, "verify_closure", "decision", did, {"note": body.note})
    db.commit()
    return _decision(d, db)


# ------------------------------------------------------------------ imports

@app.get("/api/imports", response_model=SC.ImportsInfo)
def imports(db: Session = Depends(get_db), _=Depends(current_user)):
    return {"entities": list(importer.TEMPLATES.keys()),
            "templates": {k: list(v.keys()) for k, v in importer.TEMPLATES.items()},
            "required": {k: [c for c, (_, r) in v.items() if r] for k, v in importer.TEMPLATES.items()},
            "freshness": S.data_freshness(db),
            "limits": {"max_bytes": config.max_upload_bytes(), "max_rows": config.max_import_rows()}}


@app.get("/api/imports/batches", response_model=SC.Page[SC.ImportBatchOut])
def import_batches(entity: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None,
                   limit: int = P.DEFAULT_LIMIT, offset: int = 0,
                   db: Session = Depends(get_db), _=Depends(current_user)):
    """Import history, newest first. q searches the file name and who imported it."""
    query = select(ImportBatch)
    if entity:
        query = query.where(ImportBatch.entity == entity)
    if status:
        query = query.where(ImportBatch.status == status)
    query = P.search(query, q, ImportBatch.filename, ImportBatch.created_by, ImportBatch.id)
    return P.page(db, query.order_by(ImportBatch.id.desc()), limit, offset,
                  lambda b: row(b, "id", "entity", "filename", "status", "created_at", "committed_at",
                                "created_by", "summary"))


@app.get("/api/imports/templates/{entity}", response_class=PlainTextResponse)
def template(entity: str):
    if entity not in importer.TEMPLATES:
        _404("template")
    return importer.template_csv(entity)


class ImportIn(BaseModel):
    filename: str = Field(default="upload.csv", max_length=200)
    content: str = ""
    # an Excel (.xlsx) upload, base64-encoded; converted to CSV text and checked like any CSV
    content_base64: Optional[str] = None


@app.post("/api/imports/{entity}/preview")
def import_preview(entity: str, body: ImportIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    if entity not in importer.TEMPLATES:
        _404("import entity")
    max_bytes = config.max_upload_bytes()
    sheet = None
    if body.content_base64 is not None:
        import base64
        import binascii
        from .xlsx_read import XlsxError, to_csv
        try:
            data = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "The Excel file could not be read (bad encoding).")
        if len(data) > max_bytes:
            raise HTTPException(413, f"The file is {len(data) / 1048576:.1f} MB; the limit is {max_bytes / 1048576:.1f} MB. "
                                     "Split it into smaller files.")
        try:
            body.content, sheet = to_csv(data, prefer=entity)
        except XlsxError as e:
            raise HTTPException(422, str(e))
    size = len(body.content.encode("utf-8"))
    if size > max_bytes:
        raise HTTPException(413, f"The file is {size / 1048576:.1f} MB; the limit is {max_bytes / 1048576:.1f} MB. "
                                 "Split it into smaller files.")
    rows, max_rows = importer.count_rows(body.content), config.max_import_rows()
    if rows > max_rows:
        raise HTTPException(413, f"The file has {rows:,} rows; the limit is {max_rows:,}. Split it into smaller files.")
    out = importer.preview(db, entity, body.content, body.filename, user.username)
    return {**out, "sheet": sheet}


@app.post("/api/imports/batches/{bid}/commit")
def import_commit(bid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    b = db.get(ImportBatch, bid) or _404("batch")
    try:
        summary = importer.commit(db, b, user.username)
    except ValueError as e:
        raise HTTPException(409, str(e))
    S.audit(db, user.username, "import_commit", "import_batch", bid,
            {"entity": b.entity, "filename": b.filename, "applied": summary["applied"]})
    db.commit()
    q = queue.refresh(db, f"import:{b.entity}", user.username)
    return {"batch_id": bid, **summary, "exceptions": {k: q[k] for k in ("new", "worsened", "cleared", "active")}}


# ------------------------------------------------------------------ audit

def _audit(a: AuditLog):
    return row(a, "id", "at", "username", "action", "entity", "entity_id", "details", "hash")


@app.get("/api/audit", response_model=SC.AuditPage)
def audit_log(q: Optional[str] = None, action: Optional[str] = None, username: Optional[str] = None,
              entity: Optional[str] = None, limit: int = P.DEFAULT_LIMIT, offset: int = 0,
              db: Session = Depends(get_db), _=Depends(current_user)):
    """Paged, newest first. q searches user, action, entity, entity id and the details."""
    query = select(AuditLog)
    if action:
        query = query.where(AuditLog.action == action)
    if username:
        query = query.where(AuditLog.username == username)
    if entity:
        query = query.where(AuditLog.entity == entity)
    query = P.search(query, q, AuditLog.username, AuditLog.action, AuditLog.entity, AuditLog.entity_id,
                     AuditLog.details)
    return P.page(db, query.order_by(AuditLog.id.desc()), limit, offset, _audit,
                  actions=list(db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action))),
                  users=list(db.scalars(select(AuditLog.username).distinct().order_by(AuditLog.username))))


@app.get("/api/audit/verify")
def audit_verify(db: Session = Depends(get_db), _=Depends(current_user)):
    """Recomputes the hash chain over the whole log (read-only)."""
    return S.verify_audit_chain(db)


RESET_PHRASE = "RESET DEMO DATA"


class ResetIn(BaseModel):
    confirm: str = ""


@app.post("/api/admin/reset-demo")
def reset_demo(body: ResetIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    """Drops every table (the audit log included) and reloads the synthetic demo.
    Hidden (404) unless ENABLE_DEMO_RESET=1 and AUTH_MODE=demo; needs an approver
    and the exact confirmation phrase."""
    if not config.demo_reset_enabled():
        _404("endpoint")
    if body.confirm != RESET_PHRASE:
        raise HTTPException(400, f'Send {{"confirm": "{RESET_PHRASE}"}} to wipe and reseed the demo database')
    import logging
    logging.getLogger("supplier_risk").warning("demo reset requested by %s", user.username)
    from . import db as dbmod, seed
    db.close()
    seed.reset(dbmod.engine)
    with dbmod.SessionLocal() as s:
        out = seed.seed(s)
    return out


# ------------------------------------------------------------------ the wider chain (Batch 6)

@app.get("/api/chain/map", response_model=SC.ChainMap)
def chain_map(db: Session = Depends(get_db), _=Depends(current_user)):
    return CH.map_data(db)


@app.get("/api/chain/single-points", response_model=SC.SinglePoints)
def chain_single_points(db: Session = Depends(get_db), _=Depends(current_user)):
    return CH.single_points(db, S.today())


class RegionIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius_km: float = Field(default=300, ge=10, le=3000)
    outage_days: int = Field(default=14, ge=1, le=120)


@app.post("/api/chain/region-impact", response_model=SC.RegionImpact)
def chain_region_impact(body: RegionIn, db: Session = Depends(get_db), _=Depends(current_user)):
    """What-if only: nothing is saved, so viewers may use it too."""
    return CH.region_impact(db, body.lat, body.lon, body.radius_km, body.outage_days, S.today())


@app.get("/api/products", response_model=list[SC.ProductOut])
def products(db: Session = Depends(get_db), _=Depends(current_user)):
    out = []
    for p in db.scalars(select(Product).order_by(Product.code)):
        bom = db.execute(select(BomLine, Part).join(Part, Part.id == BomLine.part_id)
                         .where(BomLine.product_id == p.id).order_by(Part.part_number)).all()
        out.append({**row(p, "id", "code", "name", "customer", "plant_id", "build_per_day", "price_per_unit", "margin_pct"),
                    "plant_code": p.plant.code,
                    "revenue_per_day": round(p.build_per_day * p.price_per_unit, 2)
                    if p.build_per_day is not None and p.price_per_unit is not None else None,
                    "bom": [{"part_id": part.id, "part_number": part.part_number, "description": part.description,
                             "criticality": part.criticality, "qty_per": b.qty_per} for b, part in bom]})
    return out


def _404(what):
    raise HTTPException(404, f"{what} not found")


from .quality_api import router as quality_router  # noqa: E402

app.include_router(quality_router)

from .signals_api import router as signals_router  # noqa: E402

app.include_router(signals_router)

from .planning_api import router as planning_router  # noqa: E402

app.include_router(planning_router)

from .portal_api import router as portal_router  # noqa: E402

app.include_router(portal_router)

from .leadership_api import router as leadership_router  # noqa: E402

app.include_router(leadership_router)

from .integrations_api import router as integrations_router  # noqa: E402
from .api_v1 import router as api_v1_router  # noqa: E402

app.include_router(integrations_router)
app.include_router(TM.router)
from .assist_api import router as assist_router  # noqa: E402
app.include_router(assist_router)
app.include_router(api_v1_router)
