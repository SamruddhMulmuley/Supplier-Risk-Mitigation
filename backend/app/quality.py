"""Lot containment and supplier corrective actions (Batch 7).

Containment
  A quality problem names a part, the supplier site it came from, and the suspect scope: explicit
  supplier lot numbers and/or a received-date range. Every matching receipt becomes a suspect lot,
  frozen at opening, with where that material is now:
    * on hand: the qty of a lot record at the plant if one exists, otherwise a FIFO estimate (usable
      stock at the plant is assumed to be the most recently received material);
    * consumed: received - on hand, i.e. already built into products. Through the bill of
      materials that gives the finished products and customers that may contain suspect parts.
  Holding a lot takes its on-hand qty out of usable stock in every projection (see
  services.containment_held), so the shortage the hold causes shows up in the part page, the
  Daily Exceptions queue and scenarios. Each on-hand lot then gets a disposition:
    use as is (a deviation: approver only, with a reason), sort (good + rejected = on hand),
    scrap, or return to supplier. Good material goes back to usable stock.
  Status: open (on-hand suspect stock not yet held) -> contained (all held or dispositioned) ->
  closed (every on-hand lot dispositioned, plus a customer decision if suspect material escaped).

Supplier corrective action (8D)
  Stages, each with a due date counted from the issue date: containment (2 days, 1 if critical) ->
  root cause and corrective action (14 days) -> implementation (30 days) -> verification (60 days
  after implementation) -> closed. A response can be accepted (moves on) or rejected (stays, due
  date + 7 days). Effectiveness is checked against receiving inspection: DPM in the 90 days before
  the issue date vs. receipts after implementation. Each open stage is a Supplier Action for the
  owner (evaluation.sync_actions), so it shows on My day and in the overdue counts.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chain as CH, services as S
from .models import (Containment, ContainmentLot, CorrectiveAction, CorrectiveActionEvent, InventoryLot, Part, Plant,
                     ReceiptRecord, SupplierSite, User, utcnow)
from .text import plural

SEVERITIES = ("minor", "major", "critical")
DISPOSITIONS = ("use_as_is", "sort", "scrap", "return")
STAGES = ("containment", "root_cause", "implementation", "verification")
STAGE_LABEL = {"containment": "Containment (D3)", "root_cause": "Root cause and corrective action (D4-D5)",
               "implementation": "Implementation (D6-D7)", "verification": "Verify effectiveness (D8)",
               "closed": "Closed", "cancelled": "Cancelled"}
STAGE_DAYS = {"containment": 2, "root_cause": 14, "implementation": 30}
VERIFY_DAYS = 60
REJECT_EXTRA_DAYS = 7
BEFORE_WINDOW_DAYS = 90
VERIFY_MIN_RECEIPTS = 3
IMPACT_HORIZON = 28
EPS = 1e-6


def _r(x: Optional[float], n: int = 2) -> Optional[float]:
    return None if x is None else round(x, n)


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def _next_number(db: Session, model, prefix: str) -> str:
    n = (db.scalar(select(func.max(model.id))) or 0) + 1
    return f"{prefix}-{n:04d}"


# =========================================================================== containment

def on_hand_by_receipt(db: Session, part_id: int, plant_id: int) -> dict[int, dict]:
    """Where each receipt of the part at the plant is now. Lot records win; otherwise FIFO:
    the latest usable stock is assumed to be the most recently received material."""
    inv = S.latest_inventory(db, part_id, plant_id)
    lots = {x.lot_number: x for x in db.scalars(select(InventoryLot).where(
        InventoryLot.part_id == part_id, InventoryLot.plant_id == plant_id))}
    q = select(ReceiptRecord).where(ReceiptRecord.part_id == part_id, ReceiptRecord.plant_id == plant_id)
    if inv is not None:
        q = q.where(ReceiptRecord.received_date <= inv.as_of)
    remaining = inv.usable_qty if inv else 0.0
    out: dict[int, dict] = {}
    for r in db.scalars(q.order_by(ReceiptRecord.received_date.desc(), ReceiptRecord.id.desc())):
        lot = lots.get(r.lot_number) if r.lot_number else None
        if lot is not None:
            held = lot.status in ("hold", "quarantine")
            qty = 0.0 if lot.status == "scrapped" else min(lot.qty, r.qty)
            if not held and lot.status != "scrapped":
                remaining = max(remaining - qty, 0.0)
            out[r.id] = {"qty": qty, "basis": "lot_record", "already_held": held}
            continue
        qty = min(r.qty, remaining)
        remaining -= qty
        out[r.id] = {"qty": qty, "basis": "estimate", "already_held": False}
    return out


def _matching_receipts(db: Session, part_id: int, site_id: int, lot_numbers: list[str],
                       start: Optional[date], end: Optional[date]) -> list[ReceiptRecord]:
    rows = db.scalars(select(ReceiptRecord).where(ReceiptRecord.part_id == part_id, ReceiptRecord.site_id == site_id)
                      .order_by(ReceiptRecord.received_date, ReceiptRecord.id)).all()
    want = set(lot_numbers)
    return [r for r in rows if (r.lot_number and r.lot_number in want)
            or (start is not None and end is not None and start <= r.received_date <= end)]


def open_containment(db: Session, user: User, *, title: str, part_id: int, site_id: int, defect: str,
                     severity: str, lot_numbers: list[str], received_from: Optional[date],
                     received_to: Optional[date], owner: str, hold: bool) -> Containment:
    part = db.get(Part, part_id) or _404("part")
    site = db.get(SupplierSite, site_id) or _404("site")
    lot_numbers = list(dict.fromkeys(x.strip() for x in lot_numbers if x and x.strip()))
    if severity not in SEVERITIES:
        raise HTTPException(422, f"severity must be one of {', '.join(SEVERITIES)}")
    if (received_from is None) != (received_to is None):
        raise HTTPException(422, "give both ends of the received-date range, or neither")
    if received_from and received_from > received_to:
        raise HTTPException(422, "received_from is after received_to")
    if not lot_numbers and received_from is None:
        raise HTTPException(422, "name the suspect lots, a received-date range, or both")
    found = _matching_receipts(db, part.id, site.id, lot_numbers, received_from, received_to)
    unknown = sorted(set(lot_numbers) - {r.lot_number for r in found})
    if unknown:
        raise HTTPException(422, f"no receipt of {part.part_number} from {site.code} has lot "
                                 f"{', '.join(unknown[:10])}")
    if not found:
        raise HTTPException(422, f"no receipt of {part.part_number} from {site.code} matches that scope")
    taken = db.execute(select(ContainmentLot.lot_number, Containment.number).join(Containment).where(
        Containment.status != "closed", ContainmentLot.receipt_id.in_([r.id for r in found]))).all()
    if taken:
        raise HTTPException(409, "already in an open containment: "
                                 + ", ".join(f"{lot} ({n})" for lot, n in taken[:10]))
    c = Containment(number=_next_number(db, Containment, "CN"), title=title, defect=defect, severity=severity,
                    part_id=part.id, site_id=site.id, lot_numbers=lot_numbers, received_from=received_from,
                    received_to=received_to, owner=owner, created_by=user.username, created_at=utcnow(), status="open")
    db.add(c)
    db.flush()
    where: dict[int, dict[int, dict]] = {}
    for r in found:
        oh = where.setdefault(r.plant_id, on_hand_by_receipt(db, part.id, r.plant_id)).get(
            r.id, {"qty": 0.0, "basis": "estimate", "already_held": False})
        db.add(ContainmentLot(containment_id=c.id, receipt_id=r.id, plant_id=r.plant_id,
                              lot_number=r.lot_number or r.receipt_number, received_date=r.received_date,
                              received_qty=r.qty, on_hand_qty=_r(oh["qty"], 4), on_hand_basis=oh["basis"],
                              already_held=oh["already_held"]))
    db.flush()
    db.refresh(c)
    S.audit(db, user.username, "open", "containment", c.number,
            {"part": part.part_number, "site": site.code, "lots": [x.lot_number for x in c.lots],
             "received_from": _iso(received_from), "received_to": _iso(received_to), "severity": severity})
    if hold:
        hold_all(db, c, user)
    else:
        _refresh_status(c)
    return c


def _needs_hold(lot: ContainmentLot) -> bool:
    return lot.on_hand_qty > EPS and not lot.already_held and lot.held_qty <= EPS and lot.disposition is None


def _refresh_status(c: Containment):
    if c.status == "closed":
        return
    if any(_needs_hold(x) for x in c.lots):
        c.status = "open"
    else:
        c.status = "contained"
        c.contained_at = c.contained_at or utcnow()


def hold_all(db: Session, c: Containment, user: User) -> list[str]:
    if c.status == "closed":
        raise HTTPException(409, f"{c.number} is closed")
    held = []
    for lot in c.lots:
        if _needs_hold(lot):
            lot.held_qty, lot.held_at = lot.on_hand_qty, utcnow()
            held.append(lot.lot_number)
    _refresh_status(c)
    if held:
        S.audit(db, user.username, "hold", "containment", c.number,
                {"lots": held, "qty": _r(sum(x.held_qty for x in c.lots if x.lot_number in held))})
    return held


def disposition(db: Session, c: Containment, lot: ContainmentLot, user: User, kind: str,
                good_qty: Optional[float], rejected_qty: Optional[float], note: str) -> None:
    if c.status == "closed":
        raise HTTPException(409, f"{c.number} is closed")
    if lot.containment_id != c.id:
        _404("lot")
    if lot.disposition:
        raise HTTPException(409, f"lot {lot.lot_number} already has a disposition ({lot.disposition})")
    if lot.on_hand_qty <= EPS:
        raise HTTPException(422, f"lot {lot.lot_number} has nothing on hand: it was consumed")
    q = lot.on_hand_qty
    note = (note or "").strip()
    if kind not in DISPOSITIONS:
        raise HTTPException(422, f"disposition must be one of {', '.join(DISPOSITIONS)}")
    if kind == "use_as_is":
        if _rank(user) < _rank_of("approver"):
            raise HTTPException(403, "using suspect material as is is a deviation: it needs approver permission")
        if len(note) < 10:
            raise HTTPException(422, "a deviation needs a reason of at least 10 characters")
        good, bad = q, 0.0
    elif kind == "sort":
        if good_qty is None or rejected_qty is None or good_qty < 0 or rejected_qty < 0:
            raise HTTPException(422, "a sort needs the good and rejected quantities")
        if abs(good_qty + rejected_qty - q) > 1e-6:
            raise HTTPException(422, f"good + rejected must equal the {q:g} on hand")
        good, bad = good_qty, rejected_qty
    else:
        good, bad = 0.0, q
    lot.disposition, lot.good_qty, lot.rejected_qty, lot.note = kind, good, bad, note
    lot.held_qty = 0.0
    lot.dispositioned_by, lot.dispositioned_on = user.username, S.today()
    if lot.already_held:  # it sits on an existing quality-hold record: release or scrap that record
        rec = db.scalars(select(InventoryLot).where(InventoryLot.part_id == c.part_id,
                                                    InventoryLot.plant_id == lot.plant_id,
                                                    InventoryLot.lot_number == lot.lot_number)).first()
        if rec is not None:
            rec.status = "released" if good > EPS else "scrapped"
    _refresh_status(c)
    S.audit(db, user.username, "disposition", "containment", c.number,
            {"lot": lot.lot_number, "disposition": kind, "good_qty": good, "rejected_qty": bad, "note": note})


def close_containment(db: Session, c: Containment, user: User, note: str, customer_decision: Optional[str]) -> None:
    if c.status == "closed":
        raise HTTPException(409, f"{c.number} is already closed")
    open_lots = [x.lot_number for x in c.lots if x.on_hand_qty > EPS and not x.disposition]
    if open_lots:
        raise HTTPException(422, "every suspect lot on hand needs a disposition first: " + ", ".join(open_lots[:10]))
    if len((note or "").strip()) < 10:
        raise HTTPException(422, "say how it was resolved (at least 10 characters)")
    escaped = sum(_consumed(x) for x in c.lots)
    if escaped > EPS and customer_decision not in ("notified", "not_required"):
        raise HTTPException(422, f"{escaped:g} suspect units were already used in production: record whether "
                                 "customers were notified (customer_decision: notified or not_required)")
    c.status, c.closed_by, c.closed_at, c.close_note = "closed", user.username, utcnow(), note.strip()
    c.customer_decision = customer_decision if escaped > EPS else None
    S.audit(db, user.username, "close", "containment", c.number,
            {"note": note.strip(), "customer_decision": c.customer_decision, "escaped_qty": _r(escaped)})


def _consumed(lot: ContainmentLot) -> float:
    return max(lot.received_qty - lot.on_hand_qty, 0.0)


def _rank(user: User) -> int:
    from .auth import RANK
    return RANK[user.role]


def _rank_of(role: str) -> int:
    from .auth import RANK
    return RANK[role]


def lot_out(x: ContainmentLot) -> dict:
    state = (x.disposition or ("held" if x.held_qty > EPS else "on existing hold" if x.already_held
                               else "to hold" if x.on_hand_qty > EPS else "consumed"))
    return {"id": x.id, "lot_number": x.lot_number, "plant_id": x.plant_id, "plant_code": x.plant.code,
            "received_date": x.received_date.isoformat(), "received_qty": x.received_qty,
            "on_hand_qty": _r(x.on_hand_qty), "on_hand_basis": x.on_hand_basis, "already_held": x.already_held,
            "consumed_qty": _r(_consumed(x)), "held_qty": _r(x.held_qty), "disposition": x.disposition,
            "good_qty": _r(x.good_qty), "rejected_qty": _r(x.rejected_qty), "dispositioned_by": x.dispositioned_by,
            "dispositioned_on": _iso(x.dispositioned_on), "note": x.note, "state": state}


def containment_out(db: Session, c: Containment) -> dict:
    lots = c.lots
    car = db.scalars(select(CorrectiveAction).where(CorrectiveAction.containment_id == c.id)).first()
    tot = lambda f: _r(sum(f(x) for x in lots))  # noqa: E731
    return {"id": c.id, "number": c.number, "title": c.title, "defect": c.defect, "severity": c.severity,
            "status": c.status, "part_id": c.part_id, "part_number": c.part.part_number,
            "part_description": c.part.description, "criticality": c.part.criticality,
            "site_id": c.site_id, "site_code": c.site.code, "supplier_id": c.site.supplier_id,
            "supplier": c.site.supplier.name, "lot_numbers": list(c.lot_numbers or []),
            "received_from": _iso(c.received_from), "received_to": _iso(c.received_to), "owner": c.owner,
            "created_by": c.created_by, "created_at": c.created_at.isoformat(timespec="seconds"),
            "contained_at": c.contained_at.isoformat(timespec="seconds") if c.contained_at else None,
            "closed_by": c.closed_by, "closed_at": c.closed_at.isoformat(timespec="seconds") if c.closed_at else None,
            "close_note": c.close_note, "customer_decision": c.customer_decision,
            "car_id": car.id if car else None, "car_number": car.number if car else None,
            "plants": sorted({x.plant.code for x in lots}),
            "totals": {"lots": len(lots), "received": tot(lambda x: x.received_qty),
                       "on_hand": tot(lambda x: x.on_hand_qty), "held": tot(lambda x: x.held_qty),
                       "consumed": tot(_consumed), "good": tot(lambda x: x.good_qty),
                       "rejected": tot(lambda x: x.rejected_qty),
                       "to_hold": sum(1 for x in lots if _needs_hold(x)),
                       "to_disposition": sum(1 for x in lots if x.on_hand_qty > EPS and not x.disposition),
                       "estimated": any(x.on_hand_basis == "estimate" for x in lots)}}


def _project(fr: dict, t: date):
    return S.E.project("p", t, IMPACT_HORIZON, fr["opening_usable"] or 0, S._demand(fr), S._receipts(fr["receipts"]),
                       fr["notes"])


def hold_impact(db: Session, c: Containment) -> list[dict]:
    """Per plant: the 28-day projection without this containment vs with all its suspect stock held."""
    if c.status == "closed":
        return []
    t = S.today()
    out = []
    for plant_id in sorted({x.plant_id for x in c.lots}):
        pending = sum(x.on_hand_qty for x in c.lots if x.plant_id == plant_id and _needs_hold(x))
        held = sum(x.held_qty for x in c.lots if x.plant_id == plant_id)
        if pending + held <= EPS:
            continue
        without = _project(S.gather_inputs(db, c.part_id, plant_id, t, IMPACT_HORIZON, containment_exclude=c.id), t)
        with_ = _project(S.gather_inputs(db, c.part_id, plant_id, t, IMPACT_HORIZON, extra_hold=pending), t)
        extra = max(with_.peak_backlog - without.peak_backlog, 0.0)
        out.append({"plant_id": plant_id, "plant_code": db.get(Plant, plant_id).code,
                    "held_qty": _r(held), "pending_hold_qty": _r(pending),
                    "first_shortage_without": _iso(without.first_shortage_date),
                    "first_shortage_with": _iso(with_.first_shortage_date),
                    "peak_backlog_without": _r(without.peak_backlog), "peak_backlog_with": _r(with_.peak_backlog),
                    "extra_short": _r(extra),
                    "downstream": CH.downstream(db, c.part_id, plant_id, extra, with_.first_shortage_date)})
    return out


def trace(db: Session, c: Containment) -> dict:
    """Suspect material already used: the products, and so the customers, that may contain it."""
    results, built_from = [], None
    for plant_id in sorted({x.plant_id for x in c.lots}):
        lots = [x for x in c.lots if x.plant_id == plant_id and _consumed(x) > EPS]
        if not lots:
            continue
        used = sum(_consumed(x) for x in lots)
        first = min(x.received_date for x in lots)
        built_from = first if built_from is None or first < built_from else built_from
        results.append(CH.downstream(db, c.part_id, plant_id, used, first))
    d = CH.combine(results) if results else {"products": [], "customers": [], "finished_units_short": 0,
                                             "revenue_at_risk": 0, "flags": []}
    return {**d, "consumed_qty": _r(sum(_consumed(x) for x in c.lots)), "built_from": _iso(built_from),
            "basis": "Suspect units used = received - on hand, shared between the products that use the part "
                     "by usage. Finished units = units used / quantity per."}


# =========================================================================== corrective actions (8D)

def _due(car: CorrectiveAction, stage: str) -> Optional[date]:
    if stage == "containment":
        return car.issued_on + timedelta(days=1 if car.severity == "critical" else STAGE_DAYS["containment"])
    if stage in STAGE_DAYS:
        return car.issued_on + timedelta(days=STAGE_DAYS[stage])
    if stage == "verification" and car.implemented_on:
        return car.implemented_on + timedelta(days=VERIFY_DAYS)
    return None


def _event(db: Session, car: CorrectiveAction, user: str, kind: str, note: str = ""):
    db.add(CorrectiveActionEvent(car_id=car.id, at=utcnow(), username=user, kind=kind, stage=car.stage, note=note))


def issue_car(db: Session, user: User, *, site_id: int, part_id: Optional[int], title: str, problem: str,
              severity: str, owner: str, supplier_contact: str, issued_on: Optional[date] = None,
              containment_id: Optional[int] = None) -> CorrectiveAction:
    site = db.get(SupplierSite, site_id) or _404("site")
    if part_id is not None:
        db.get(Part, part_id) or _404("part")
    if severity not in SEVERITIES:
        raise HTTPException(422, f"severity must be one of {', '.join(SEVERITIES)}")
    if containment_id is not None:
        db.get(Containment, containment_id) or _404("containment")
        dup = db.scalars(select(CorrectiveAction).where(CorrectiveAction.containment_id == containment_id,
                                                        CorrectiveAction.stage != "cancelled")).first()
        if dup:
            raise HTTPException(409, f"{dup.number} already covers this containment")
    car = CorrectiveAction(number=_next_number(db, CorrectiveAction, "SCAR"), title=title, problem=problem,
                           severity=severity, supplier_id=site.supplier_id, site_id=site.id, part_id=part_id,
                           containment_id=containment_id, owner=owner, supplier_contact=supplier_contact,
                           issued_on=issued_on or S.today(), stage="containment", created_by=user.username,
                           created_at=utcnow())
    db.add(car)
    db.flush()
    car.stage_due = _due(car, "containment")
    _event(db, car, user.username, "issued", f"Issued to {site.code}" + (f" ({supplier_contact})" if supplier_contact else ""))
    S.audit(db, user.username, "issue", "corrective_action", car.number,
            {"site": site.code, "part_id": part_id, "severity": severity, "containment_id": containment_id})
    return car


def respond(db: Session, car: CorrectiveAction, user: User, *, accept: bool, note: str,
            containment_response: str = "", root_cause: str = "", corrective_action: str = "",
            preventive_action: str = "", implemented_on: Optional[date] = None) -> None:
    """Record the supplier's response to the current stage and accept it (move on) or reject it."""
    if car.stage not in ("containment", "root_cause", "implementation"):
        raise HTTPException(409, f"{car.number} is at {car.stage}: nothing to respond to")
    note = (note or "").strip()
    if not accept:
        if len(note) < 10:
            raise HTTPException(422, "say why the response is rejected (at least 10 characters)")
        car.rejections += 1
        car.stage_due = max(car.stage_due or S.today(), S.today()) + timedelta(days=REJECT_EXTRA_DAYS)
        _event(db, car, user.username, "rejected", note)
        S.audit(db, user.username, "reject", "corrective_action", car.number, {"stage": car.stage, "note": note})
        return
    need = lambda v, what: (v or "").strip() if len((v or "").strip()) >= 10 else _422(  # noqa: E731
        f"{what} is needed (at least 10 characters)")
    if car.stage == "containment":
        car.containment_response = need(containment_response, "the supplier's containment")
        nxt = "root_cause"
    elif car.stage == "root_cause":
        car.root_cause = need(root_cause, "the root cause")
        car.corrective_action = need(corrective_action, "the corrective action")
        nxt = "implementation"
    else:
        if implemented_on is None:
            raise HTTPException(422, "the implementation date is needed")
        if implemented_on > S.today() or implemented_on < car.issued_on:
            raise HTTPException(422, "the implementation date must be between the issue date and today")
        car.implemented_on = implemented_on
        car.preventive_action = (preventive_action or "").strip()
        nxt = "verification"
    _event(db, car, user.username, "accepted", note or STAGE_LABEL[car.stage])
    S.audit(db, user.username, "accept", "corrective_action", car.number, {"stage": car.stage, "next": nxt})
    car.stage = nxt
    car.stage_due = _due(car, nxt)


def effectiveness(db: Session, car: CorrectiveAction) -> dict:
    """Receiving-inspection DPM before the issue date vs. after implementation."""
    q = select(ReceiptRecord).where(ReceiptRecord.site_id == car.site_id)
    if car.part_id:
        q = q.where(ReceiptRecord.part_id == car.part_id)
    rows = db.scalars(q).all()

    def win(rs):
        insp = sum(r.inspected_qty for r in rs)
        defects = sum(r.defective_qty for r in rs)
        n = sum(1 for r in rs if r.inspected_qty > 0)
        return {"receipts": len(rs), "inspected_receipts": n, "inspected": insp, "defective": defects,
                "dpm": _r(defects / insp * 1e6, 0) if insp else None}

    start = car.issued_on - timedelta(days=BEFORE_WINDOW_DAYS)
    before = win([r for r in rows if start <= r.received_date < car.issued_on])
    after = win([r for r in rows if car.implemented_on and r.received_date >= car.implemented_on])
    if not car.implemented_on:
        verdict, why = "not_implemented", "No implementation date yet."
    elif after["inspected_receipts"] < VERIFY_MIN_RECEIPTS:
        verdict = "not_enough_data"
        why = (f"{plural(after['inspected_receipts'], 'inspected receipt')} since {car.implemented_on.isoformat()}; "
               f"at least {VERIFY_MIN_RECEIPTS} are needed.")
    elif after["defective"] == 0:
        verdict, why = "effective", f"No defects in {after['inspected']:g} units inspected since the fix."
    elif before["dpm"] and after["dpm"] is not None and after["dpm"] <= before["dpm"] / 2:
        verdict, why = "effective", f"DPM fell from {before['dpm']:g} to {after['dpm']:g} (at least halved)."
    else:
        verdict = "not_effective"
        why = (f"DPM {after['dpm']:g} since the fix vs {before['dpm']:g} before: not at least halved."
               if before["dpm"] is not None else f"DPM {after['dpm']:g} since the fix, with no baseline before.")
    return {"before": before, "after": after, "before_from": start.isoformat(), "verdict": verdict, "why": why,
            "rule": f"Effective when at least {VERIFY_MIN_RECEIPTS} inspected receipts after implementation show "
                    f"no defects, or a DPM at most half of the {BEFORE_WINDOW_DAYS} days before the issue date."}


def verify(db: Session, car: CorrectiveAction, user: User, effective: bool, note: str) -> None:
    if car.stage != "verification":
        raise HTTPException(409, f"{car.number} is not waiting for verification")
    note = (note or "").strip()
    ev = effectiveness(db, car)
    if effective:
        if ev["verdict"] != "effective":
            if _rank(user) < _rank_of("approver"):
                raise HTTPException(403, f"the data says {ev['verdict'].replace('_', ' ')}: closing it as effective "
                                         "anyway needs approver permission")
            if len(note) < 10:
                raise HTTPException(422, "closing against the data needs a reason of at least 10 characters")
        car.stage, car.stage_due, car.effective = "closed", None, True
        car.closed_by, car.closed_at, car.close_note = user.username, utcnow(), note
        _event(db, car, user.username, "verified", note or ev["why"])
        S.audit(db, user.username, "verify", "corrective_action", car.number,
                {"effective": True, "verdict": ev["verdict"], "note": note})
    else:
        if len(note) < 10:
            raise HTTPException(422, "say why it is not effective (at least 10 characters)")
        _event(db, car, user.username, "reopened", note)
        car.stage, car.implemented_on, car.effective = "root_cause", None, None
        car.rejections += 1
        car.stage_due = S.today() + timedelta(days=STAGE_DAYS["root_cause"])
        S.audit(db, user.username, "reopen", "corrective_action", car.number, {"verdict": ev["verdict"], "note": note})


def cancel(db: Session, car: CorrectiveAction, user: User, note: str) -> None:
    if car.stage in ("closed", "cancelled"):
        raise HTTPException(409, f"{car.number} is already {car.stage}")
    if len((note or "").strip()) < 10:
        raise HTTPException(422, "say why it is cancelled (at least 10 characters)")
    _event(db, car, user.username, "cancelled", note.strip())
    car.stage, car.stage_due = "cancelled", None
    car.closed_by, car.closed_at, car.close_note = user.username, utcnow(), note.strip()
    S.audit(db, user.username, "cancel", "corrective_action", car.number, {"note": note.strip()})


def car_out(db: Session, car: CorrectiveAction, t: Optional[date] = None) -> dict:
    t = t or S.today()
    open_ = car.stage in STAGES
    cn = db.get(Containment, car.containment_id) if car.containment_id else None
    return {"id": car.id, "number": car.number, "title": car.title, "problem": car.problem, "severity": car.severity,
            "supplier_id": car.supplier_id, "supplier": car.supplier.name, "site_id": car.site_id,
            "site_code": car.site.code, "part_id": car.part_id, "part_number": car.part.part_number if car.part else None,
            "containment_id": car.containment_id, "containment_number": cn.number if cn else None,
            "owner": car.owner, "supplier_contact": car.supplier_contact, "issued_on": car.issued_on.isoformat(),
            "stage": car.stage, "stage_label": STAGE_LABEL[car.stage], "stage_due": _iso(car.stage_due),
            "overdue": bool(open_ and car.stage_due and car.stage_due < t),
            "days_to_due": (car.stage_due - t).days if open_ and car.stage_due else None,
            "age_days": (t - car.issued_on).days, "rejections": car.rejections,
            "containment_response": car.containment_response, "root_cause": car.root_cause,
            "corrective_action": car.corrective_action, "preventive_action": car.preventive_action,
            "implemented_on": _iso(car.implemented_on), "effective": car.effective, "closed_by": car.closed_by,
            "closed_at": car.closed_at.isoformat(timespec="seconds") if car.closed_at else None,
            "close_note": car.close_note, "created_by": car.created_by,
            "steps": [{"stage": s, "label": STAGE_LABEL[s],
                       "state": ("done" if car.stage in ("closed",) or (open_ and STAGES.index(s) < STAGES.index(car.stage))
                                 else "current" if s == car.stage else "todo")} for s in STAGES]}


def car_detail(db: Session, car: CorrectiveAction) -> dict:
    return {**car_out(db, car), "effectiveness": effectiveness(db, car),
            "events": [{"at": e.at.isoformat(timespec="seconds"), "username": e.username, "kind": e.kind,
                        "stage": e.stage, "stage_label": STAGE_LABEL.get(e.stage, e.stage), "note": e.note}
                       for e in car.events]}


def _404(what):
    raise HTTPException(404, f"{what} not found")


def _422(msg):
    raise HTTPException(422, msg)
