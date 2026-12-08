"""HTTP endpoints for lot containment and supplier corrective actions (rules in quality.py)."""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import paging as P, quality as Q, queue, schemas as SC, services as S
from .auth import current_user, require
from .db import get_db
from .models import (Containment, ContainmentLot, CorrectiveAction, Part, ReceiptRecord, Supplier, SupplierSite,
                     User)

router = APIRouter()


def _user_exists(db: Session, username: str):
    if not db.scalars(select(User).where(User.username == username)).first():
        raise HTTPException(400, f"unknown user: {username}")


def _get(db: Session, model, id_: int, what: str):
    x = db.get(model, id_)
    if x is None:
        raise HTTPException(404, f"{what} not found")
    return x


def _changed(db: Session, trigger: str, user: User):
    """Holds change usable stock and stages change actions: refresh the queue (which also syncs actions)."""
    db.flush()
    queue.refresh(db, trigger, user.username)
    db.commit()


# --------------------------------------------------------------------------- containment

@router.get("/api/containments", response_model=SC.ContainmentPage)
def list_containments(status: str = "active", q: Optional[str] = None, part_id: Optional[int] = None,
                      site_id: Optional[int] = None, supplier_id: Optional[int] = None,
                      limit: int = P.DEFAULT_LIMIT, offset: int = 0,
                      db: Session = Depends(get_db), user: User = Depends(current_user)):
    """status: active (open + contained, default), open, contained, closed or all."""
    query = select(Containment).join(Part, Part.id == Containment.part_id).join(
        SupplierSite, SupplierSite.id == Containment.site_id)
    if status == "active":
        query = query.where(Containment.status != "closed")
    elif status != "all":
        query = query.where(Containment.status == status)
    if part_id:
        query = query.where(Containment.part_id == part_id)
    if site_id:
        query = query.where(Containment.site_id == site_id)
    if supplier_id:
        query = query.where(SupplierSite.supplier_id == supplier_id)
    query = P.search(query, q, Containment.number, Containment.title, Containment.defect, Part.part_number,
                     SupplierSite.code, also=lambda w: Containment.id.in_(
                         select(ContainmentLot.containment_id).where(P.contains(ContainmentLot.lot_number, w))))
    query = query.order_by((Containment.status == "closed"), Containment.created_at.desc(), Containment.id.desc())
    all_ = db.scalars(select(Containment.status)).all()
    counts = {k: sum(1 for s in all_ if s == k) for k in ("open", "contained", "closed")}
    counts["active"] = counts["open"] + counts["contained"]
    return P.page(db, query, limit, offset, lambda c: Q.containment_out(db, c), counts=counts)


@router.get("/api/containments/receipts")
def suspect_receipts(part_id: int, site_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Receipts of a part from a site (newest first) with their lot numbers: the picker for a new containment."""
    rows = db.scalars(select(ReceiptRecord).where(ReceiptRecord.part_id == part_id, ReceiptRecord.site_id == site_id)
                      .order_by(ReceiptRecord.received_date.desc(), ReceiptRecord.id.desc()).limit(60)).all()
    return [{"receipt_number": r.receipt_number, "lot_number": r.lot_number, "plant_id": r.plant_id,
             "received_date": r.received_date.isoformat(), "qty": r.qty, "defective_qty": r.defective_qty}
            for r in rows]


class ContainmentIn(BaseModel):
    title: str = Field(min_length=5, max_length=200)
    part_id: int
    site_id: int
    defect: str = Field(default="", max_length=4000)
    severity: str = "major"
    lot_numbers: list[str] = Field(default_factory=list, max_length=200)
    received_from: Optional[date] = None
    received_to: Optional[date] = None
    owner: str
    hold: bool = True


def _detail(db: Session, c: Containment) -> dict:
    return {**Q.containment_out(db, c), "lots": [Q.lot_out(x) for x in c.lots],
            "impact": Q.hold_impact(db, c), "trace": Q.trace(db, c)}


@router.post("/api/containments")
def create_containment(body: ContainmentIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    _user_exists(db, body.owner)
    c = Q.open_containment(db, user, **body.model_dump())
    _changed(db, f"containment:{c.number}", user)
    return _detail(db, c)


@router.get("/api/containments/{cid}")
def get_containment(cid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _detail(db, _get(db, Containment, cid, "containment"))


@router.post("/api/containments/{cid}/hold")
def hold_containment(cid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    c = _get(db, Containment, cid, "containment")
    held = Q.hold_all(db, c, user)
    _changed(db, f"containment:{c.number}", user)
    return {**_detail(db, c), "held_now": held}


class DispositionIn(BaseModel):
    disposition: str
    good_qty: Optional[float] = None
    rejected_qty: Optional[float] = None
    note: str = Field(default="", max_length=2000)


@router.post("/api/containments/{cid}/lots/{lot_id}/disposition")
def disposition_lot(cid: int, lot_id: int, body: DispositionIn, db: Session = Depends(get_db),
                    user: User = Depends(require("analyst"))):
    c = _get(db, Containment, cid, "containment")
    lot = _get(db, ContainmentLot, lot_id, "lot")
    Q.disposition(db, c, lot, user, body.disposition, body.good_qty, body.rejected_qty, body.note)
    _changed(db, f"containment:{c.number}", user)
    return _detail(db, c)


class CloseContainmentIn(BaseModel):
    note: str = Field(default="", max_length=2000)
    customer_decision: Optional[str] = None


@router.post("/api/containments/{cid}/close")
def close_containment(cid: int, body: CloseContainmentIn, db: Session = Depends(get_db),
                      user: User = Depends(require("analyst"))):
    c = _get(db, Containment, cid, "containment")
    Q.close_containment(db, c, user, body.note, body.customer_decision)
    _changed(db, f"containment:{c.number}", user)
    return _detail(db, c)


class ScarFromContainmentIn(BaseModel):
    owner: str
    supplier_contact: str = Field(default="", max_length=200)


@router.post("/api/containments/{cid}/scar")
def scar_from_containment(cid: int, body: ScarFromContainmentIn, db: Session = Depends(get_db),
                          user: User = Depends(require("analyst"))):
    c = _get(db, Containment, cid, "containment")
    _user_exists(db, body.owner)
    lots = ", ".join(x.lot_number for x in c.lots[:12]) + (" ..." if len(c.lots) > 12 else "")
    car = Q.issue_car(db, user, site_id=c.site_id, part_id=c.part_id, title=c.title,
                      problem=f"{c.defect}\n\nSuspect lots ({c.number}): {lots}".strip(), severity=c.severity,
                      owner=body.owner, supplier_contact=body.supplier_contact, containment_id=c.id)
    _changed(db, f"scar:{car.number}", user)
    return Q.car_detail(db, car)


# --------------------------------------------------------------------------- corrective actions

@router.get("/api/cars", response_model=SC.CarPage)
def list_cars(status: str = "open", q: Optional[str] = None, supplier_id: Optional[int] = None,
              owner: Optional[str] = None, limit: int = P.DEFAULT_LIMIT, offset: int = 0,
              db: Session = Depends(get_db), user: User = Depends(current_user)):
    """status: open (default), overdue, closed (closed or cancelled) or all. Open ones soonest-due first."""
    t = S.today()
    open_stages = Q.STAGES
    query = select(CorrectiveAction).join(Supplier, Supplier.id == CorrectiveAction.supplier_id).join(
        SupplierSite, SupplierSite.id == CorrectiveAction.site_id)
    if status == "open":
        query = query.where(CorrectiveAction.stage.in_(open_stages))
    elif status == "overdue":
        query = query.where(CorrectiveAction.stage.in_(open_stages), CorrectiveAction.stage_due < t)
    elif status == "closed":
        query = query.where(CorrectiveAction.stage.in_(("closed", "cancelled")))
    if supplier_id:
        query = query.where(CorrectiveAction.supplier_id == supplier_id)
    if owner:
        query = query.where(CorrectiveAction.owner == owner)
    query = P.search(query, q, CorrectiveAction.number, CorrectiveAction.title, CorrectiveAction.problem,
                     Supplier.name, SupplierSite.code)
    if status == "closed":
        query = query.order_by(CorrectiveAction.closed_at.desc(), CorrectiveAction.id.desc())
    else:
        query = query.order_by(CorrectiveAction.stage_due.is_(None), CorrectiveAction.stage_due, CorrectiveAction.id)
    rows = db.execute(select(CorrectiveAction.stage, CorrectiveAction.stage_due)).all()
    counts = {"open": sum(1 for s, _ in rows if s in open_stages),
              "overdue": sum(1 for s, d in rows if s in open_stages and d and d < t),
              "closed": sum(1 for s, _ in rows if s in ("closed", "cancelled"))}
    counts.update({st: sum(1 for s, _ in rows if s == st) for st in open_stages})
    return P.page(db, query, limit, offset, lambda c: Q.car_out(db, c, t), counts=counts)


class CarIn(BaseModel):
    site_id: int
    part_id: Optional[int] = None
    title: str = Field(min_length=5, max_length=200)
    problem: str = Field(default="", max_length=4000)
    severity: str = "major"
    owner: str
    supplier_contact: str = Field(default="", max_length=200)


@router.post("/api/cars")
def create_car(body: CarIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    _user_exists(db, body.owner)
    car = Q.issue_car(db, user, **body.model_dump())
    _changed(db, f"scar:{car.number}", user)
    return Q.car_detail(db, car)


@router.get("/api/cars/{cid}")
def get_car(cid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return Q.car_detail(db, _get(db, CorrectiveAction, cid, "corrective action"))


class RespondIn(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=2000)
    containment_response: str = Field(default="", max_length=4000)
    root_cause: str = Field(default="", max_length=4000)
    corrective_action: str = Field(default="", max_length=4000)
    preventive_action: str = Field(default="", max_length=4000)
    implemented_on: Optional[date] = None


@router.post("/api/cars/{cid}/respond")
def respond_car(cid: int, body: RespondIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    car = _get(db, CorrectiveAction, cid, "corrective action")
    Q.respond(db, car, user, **body.model_dump())
    _changed(db, f"scar:{car.number}", user)
    return Q.car_detail(db, car)


class VerifyIn(BaseModel):
    effective: bool
    note: str = Field(default="", max_length=2000)


@router.post("/api/cars/{cid}/verify")
def verify_car(cid: int, body: VerifyIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    car = _get(db, CorrectiveAction, cid, "corrective action")
    Q.verify(db, car, user, body.effective, body.note)
    _changed(db, f"scar:{car.number}", user)
    return Q.car_detail(db, car)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=2000)


@router.post("/api/cars/{cid}/cancel")
def cancel_car(cid: int, body: NoteIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    car = _get(db, CorrectiveAction, cid, "corrective action")
    Q.cancel(db, car, user, body.note)
    _changed(db, f"scar:{car.number}", user)
    return Q.car_detail(db, car)
