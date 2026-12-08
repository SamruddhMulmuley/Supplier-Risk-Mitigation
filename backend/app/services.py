"""Bridge between the database and the pure engine: gathers inputs, freezes them,
and computes scenarios, impacts, exceptions, metrics and backup readiness."""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import engine as E
from .models import (ApprovedSource, AuditLog, CapacityPool, Decision, DemandLine, ImportBatch, Incident,
                     IncidentSite, InventoryLot, InventorySnapshot, SiteClosure, Part, Plant, POLine, QualificationEvidence, ReceiptRecord, Supplier,
                     SupplierSite, utcnow)
from .text import day, plural

STALE_INVENTORY_DAYS = 3
ALLOCATING_STATUSES = ("proposed", "approved", "completed", "verified")


def today() -> date:
    v = os.environ.get("DEMO_TODAY")
    return date.fromisoformat(v) if v else date.today()


AUDIT_LOCK_KEY = 815_204_771  # pg advisory lock id that serialises audit appends


def audit_hash(prev_hash: str | None, at, username, action, entity, entity_id, details) -> str:
    """Canonical hash of one audit row chained to the previous row's hash.
    Keep in step with the copy frozen in migrations/versions/0002."""
    payload = json.dumps({"prev": prev_hash or "", "at": at.isoformat(timespec="microseconds"),
                          "username": username, "action": action, "entity": entity,
                          "entity_id": entity_id, "details": details},
                         sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def audit(db: Session, user: str, action: str, entity: str, entity_id, details: dict | None = None):
    """Append one row to the hash-chained, append-only audit log. On PostgreSQL an
    advisory transaction lock makes concurrent writers take turns, so two rows can
    never claim the same predecessor."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": AUDIT_LOCK_KEY})
    db.flush()  # earlier rows of this transaction must be visible as predecessors
    prev = db.scalars(select(AuditLog.hash).order_by(AuditLog.id.desc()).limit(1)).first()
    eid = str(entity_id) if entity_id is not None else None
    det = json.loads(json.dumps(details or {}, default=str))  # store exactly what was hashed
    at = utcnow()
    db.add(AuditLog(at=at, username=user, action=action, entity=entity, entity_id=eid, details=det,
                    prev_hash=prev, hash=audit_hash(prev, at, user, action, entity, eid, det)))
    db.flush()


def verify_audit_chain(db: Session) -> dict:
    """Recompute every hash in id order. Any edited, deleted or re-ordered row breaks the chain."""
    prev = None
    n = 0
    for a in db.scalars(select(AuditLog).order_by(AuditLog.id)):
        n += 1
        expect = audit_hash(prev, a.at, a.username, a.action, a.entity, a.entity_id, a.details)
        if a.prev_hash != prev or a.hash != expect:
            return {"ok": False, "checked": n, "first_bad_id": a.id,
                    "reason": "previous-hash link broken" if a.prev_hash != prev else "row content does not match its hash"}
        prev = a.hash
    return {"ok": True, "checked": n, "first_bad_id": None, "head": prev}


# --------------------------------------------------------------------------- inputs

def latest_inventory(db: Session, part_id: int, plant_id: int) -> Optional[InventorySnapshot]:
    return db.scalars(select(InventorySnapshot).where(
        InventorySnapshot.part_id == part_id, InventorySnapshot.plant_id == plant_id
    ).order_by(InventorySnapshot.as_of.desc()).limit(1)).first()


def to_base_qty(part: Part, qty: float, uom: str) -> Optional[float]:
    if not uom or uom == part.uom:
        return qty
    factor = (part.uom_conversions or {}).get(uom)
    return qty * factor if factor else None


def usable_date_for(po: POLine, plant: Plant) -> Optional[date]:
    if po.commit_date is None:
        return None
    d = po.commit_date
    if po.arrival_time and plant.receipt_cutoff and po.arrival_time > plant.receipt_cutoff:
        d += timedelta(days=1)  # after the daily cutoff: counts next day
    return d + timedelta(days=plant.inspection_days or 0)


def containment_held(db: Session, part_id: int, plant_id: int, inv_as_of: Optional[date],
                     exclude: Optional[int] = None) -> tuple[float, list[str]]:
    """Units of suspect material that a containment keeps out of usable stock. The inventory
    snapshot comes from the ERP, which does not know about holds placed here: a held lot is always
    subtracted. Scrapped or returned material is subtracted from snapshots taken on or before the
    disposition date (a later snapshot already reflects it). Lots already on a quality hold are not
    in usable stock, so they are never subtracted twice."""
    from .models import Containment, ContainmentLot
    rows = db.execute(select(ContainmentLot, Containment.number).join(Containment)
                      .where(Containment.part_id == part_id, ContainmentLot.plant_id == plant_id,
                             ContainmentLot.already_held.is_(False))).all()
    qty, refs = 0.0, []
    for lot, number in rows:
        if exclude is not None and lot.containment_id == exclude:
            continue
        q = lot.held_qty
        if lot.disposition and lot.rejected_qty and inv_as_of is not None and lot.dispositioned_on \
                and inv_as_of <= lot.dispositioned_on:
            q += lot.rejected_qty
        if q > 0:
            qty += q
            refs.append(f"{number} {lot.lot_number}")
    return qty, refs


def gather_inputs(db: Session, part_id: int, plant_id: int, start: date, horizon: int,
                  po_overrides: dict[int, date] | None = None,
                  demand_overrides: dict[date, float] | None = None,
                  containment_exclude: Optional[int] = None, extra_hold: float = 0.0) -> dict:
    """Read operational records once and freeze them as plain JSON-able data."""
    part = db.get(Part, part_id)
    plant = db.get(Plant, plant_id)
    flags: list[E.InputFlag] = []
    notes: list[str] = []

    inv = latest_inventory(db, part_id, plant_id)
    if inv is None:
        opening, quarantined, inv_as_of = None, None, None
        flags.append(E.InputFlag("Usable stock", "unknown", "no inventory snapshot - treated as 0 for projection"))
    else:
        opening, quarantined, inv_as_of = inv.usable_qty, inv.quarantined_qty, inv.as_of.isoformat()
        age = (start - inv.as_of).days
        if age > STALE_INVENTORY_DAYS:
            flags.append(E.InputFlag("Usable stock", "stale", f"snapshot {day(inv.as_of)} is {age} days old"))
        else:
            flags.append(E.InputFlag("Usable stock", "confirmed", f"snapshot {day(inv.as_of)}"))
        if inv.quarantined_qty:
            notes.append(f"{inv.quarantined_qty:g} quarantined units excluded from usable stock")
        held, refs = containment_held(db, part_id, plant_id, inv.as_of, containment_exclude)
        held += extra_hold
        if held > 0:
            cut = min(held, opening)
            opening -= cut
            notes.append(f"{cut:g} suspect units on containment hold excluded from usable stock"
                         + (f": {', '.join(refs[:4])}" if refs else ""))
    lots = held_lots(db, part_id, plant_id)
    if lots:
        notes.append(f"{sum(x.qty for x in lots):g} units held in {plural(len(lots), 'lot')} are not counted as usable: "
                     + ", ".join(f"{x.lot_number} {x.qty:g} ({x.hold_reason or x.status}, release "
                                 f"{x.expected_release_date or 'unknown'})" for x in lots[:4]))

    end = start + timedelta(days=horizon - 1)
    dem_rows = db.scalars(select(DemandLine).where(
        DemandLine.part_id == part_id, DemandLine.plant_id == plant_id,
        DemandLine.demand_date >= start, DemandLine.demand_date <= end)).all()
    demand = {d.demand_date: d.qty for d in dem_rows}
    # firm customer orders only (Batch 15): a line with no split counts as all firm
    firm = {d.demand_date: (d.qty if d.firm_qty is None else min(d.firm_qty, d.qty)) for d in dem_rows}
    if demand_overrides:
        demand.update(demand_overrides)
        firm.update(demand_overrides)
    if not dem_rows:
        flags.append(E.InputFlag("Demand", "unknown", "no dated demand in horizon"))
    else:
        flags.append(E.InputFlag("Demand", "confirmed", f"{len(dem_rows)} dated demand lines"))

    receipts = []
    excluded = []
    pos = db.scalars(select(POLine).where(
        POLine.part_id == part_id, POLine.plant_id == plant_id, POLine.status == "open")).all()
    unconfirmed = 0
    for po in pos:
        ref = f"{po.po_number}/{po.line_number}"
        qty = to_base_qty(part, po.qty, po.uom)
        if qty is None:
            excluded.append({"ref": ref, "qty": po.qty, "reason": f"unknown unit of measure {po.uom}"})
            flags.append(E.InputFlag(f"UoM for {ref}", "unknown", f"{po.uom} has no conversion to {part.uom}"))
            continue
        commit = (po_overrides or {}).get(po.id, po.commit_date)
        if commit is None:
            excluded.append({"ref": ref, "qty": qty, "reason": "no commitment date"})
            flags.append(E.InputFlag(f"Commit date {ref}", "unknown"))
            continue
        tmp = POLine(commit_date=commit, arrival_time=po.arrival_time)
        ud = usable_date_for(tmp, plant)
        if not po.confirmed:
            unconfirmed += 1
        receipts.append({"ref": ref, "qty": qty, "usable_date": ud.isoformat(), "site_id": po.site_id,
                         "kind": "po", "in_transit": po.in_transit, "po_line_id": po.id,
                         "dock_date": commit.isoformat(), "confirmed": po.confirmed,
                         "note": f"dock {commit} + {plant.inspection_days}d inspection"
                                 + (" (after cutoff, +1d)" if po.arrival_time and po.arrival_time > plant.receipt_cutoff else "")})
    if unconfirmed:
        flags.append(E.InputFlag("PO confirmations", "assumed", f"{plural(unconfirmed, 'open PO line')} not confirmed by supplier"))

    return {
        "part": {"id": part.id, "part_number": part.part_number, "uom": part.uom,
                 "revision": part.current_revision, "criticality": part.criticality},
        "plant": {"id": plant.id, "code": plant.code, "inspection_days": plant.inspection_days,
                  "receipt_cutoff": plant.receipt_cutoff.isoformat() if plant.receipt_cutoff else None},
        "start_date": start.isoformat(), "horizon_days": horizon,
        "opening_usable": opening, "quarantined": quarantined, "inventory_as_of": inv_as_of,
        "demand": {k.isoformat(): v for k, v in sorted(demand.items())},
        "demand_firm": {k.isoformat(): v for k, v in sorted(firm.items())},
        "forecast_in_demand": any(abs(firm.get(k, 0) - v) > 1e-9 for k, v in demand.items()),
        "receipts": receipts, "receipts_excluded_at_load": excluded,
        "flags": [f.__dict__ for f in flags], "notes": notes,
    }


def _receipts(frozen_list: list[dict]) -> list[E.Receipt]:
    return [E.Receipt(ref=r["ref"], qty=r["qty"], usable_date=date.fromisoformat(r["usable_date"]),
                      site_id=r.get("site_id"), kind=r.get("kind", "po"), in_transit=r.get("in_transit", False),
                      note=r.get("note", "")) for r in frozen_list]


def _demand(frozen: dict) -> dict[date, float]:
    return {date.fromisoformat(k): v for k, v in frozen["demand"].items()}


# --------------------------------------------------------------------------- capacity

def pool_capacity_available(db: Session, pool: Optional[CapacityPool], exclude_decision_id: int | None = None):
    """Return (available, allocations, note). A pool's capacity may only be allocated
    once across plants: approved/completed/verified decisions consume it. Proposed
    decisions are listed and flagged but do not consume it until approved.
    Unknown allocation data is flagged for review."""
    if pool is None:
        return None, [], "no capacity pool recorded - capacity unknown"
    q = select(Decision).where(Decision.capacity_pool_id == pool.id, Decision.status.in_(ALLOCATING_STATUSES))
    allocs = [d for d in db.scalars(q).all() if d.id != exclude_decision_id]
    committed = sum(d.allocated_qty for d in allocs if d.status != "proposed")
    pending = sum(d.allocated_qty for d in allocs if d.status == "proposed")
    details = [{"decision_id": d.id, "plant_id": d.plant_id, "qty": d.allocated_qty, "status": d.status}
               for d in allocs]
    notes = []
    if pool.capacity_units is None:
        return None, details, "pool capacity unknown"
    if not pool.allocation_known:
        notes.append(f"Shared capacity pool {pool.code}: allocation data across plants is incomplete - "
                     "conflict flagged for review before committing")
    if pending:
        notes.append(f"{pending:g} units in pool {pool.code} are requested by decisions still pending approval")
    return max(pool.capacity_units - committed, 0.0), details, "; ".join(notes)


# --------------------------------------------------------------------------- scenario

RESPONSE_TYPES = ("alternate", "transfer", "expedite", "lot_release")
RESPONSE_LABEL = {"alternate": "Alternate source", "transfer": "Transfer from plant", "expedite": "Expedite PO",
                  "lot_release": "Release held lot"}


def incident_sites(db: Session, incident: Incident) -> list[dict]:
    """Every site the incident hits: its own site first, then any further sites."""
    out = [{"site_id": incident.site_id, "site_code": incident.site.code,
            "expected_restart": _iso(incident.expected_restart_date),
            "restart_to_ship_days": incident.restart_to_ship_days, "capacity_pct": incident.capacity_pct or 0.0}]
    for x in db.scalars(select(IncidentSite).where(IncidentSite.incident_id == incident.id).order_by(IncidentSite.id)):
        out.append({"site_id": x.site_id, "site_code": x.site.code, "expected_restart": _iso(x.expected_restart_date),
                    "restart_to_ship_days": x.restart_to_ship_days, "capacity_pct": x.capacity_pct or 0.0})
    return out


def site_closures(db: Session, site_id: int, start: date, until: date) -> list[dict]:
    rows = db.scalars(select(SiteClosure).where(SiteClosure.site_id == site_id, SiteClosure.end_date >= start,
                                                SiteClosure.start_date <= until)).all()
    return [{"start": c.start_date.isoformat(), "end": c.end_date.isoformat(), "reason": c.reason} for c in rows]


def held_lots(db: Session, part_id: int, plant_id: int) -> list[InventoryLot]:
    return db.scalars(select(InventoryLot).where(InventoryLot.part_id == part_id, InventoryLot.plant_id == plant_id,
                                                 InventoryLot.status.in_(("hold", "quarantine")))
                      .order_by(InventoryLot.expected_release_date)).all()


def _closures(lst) -> list[E.Closure]:
    return [E.Closure(date.fromisoformat(c["start"]), date.fromisoformat(c["end"]), c.get("reason", "")) for c in lst or []]


def _freeze_alternate(db, src: ApprovedSource, part: Part, plant: Plant, start: date, req: dict) -> dict:
    alt_flags = []
    lead = {"activation_days": src.activation_days, "production_days": src.production_days,
            "transit_days": src.transit_days}
    missing = [k for k, v in lead.items() if v is None]
    closures = site_closures(db, src.site_id, start, start + timedelta(days=180))
    arrival, calendar_note = None, ""
    if req.get("arrival_date"):
        arrival = date.fromisoformat(str(req["arrival_date"]))
        alt_flags.append({"name": f"Arrival {src.site.code}", "status": "assumed", "note": "planner-entered arrival date"})
    elif missing:
        alt_flags.append({"name": f"Lead time {src.site.code}", "status": "unknown", "note": f"missing {', '.join(missing)}"})
    else:
        ship, hit = E.add_working_days(start, lead["activation_days"] + lead["production_days"], _closures(closures))
        arrival = ship + timedelta(days=lead["transit_days"] + (plant.inspection_days or 0))
        plain = start + timedelta(days=sum(lead.values()) + (plant.inspection_days or 0))
        if arrival > plain:
            calendar_note = f"{plural((arrival - plain).days, 'day')} later because the site is closed ({'; '.join(hit)})"
        st = "confirmed" if all(k in (src.verified_fields or []) for k in lead) else "assumed"
        alt_flags.append({"name": f"Lead time {src.site.code}", "status": st,
                          "note": f"activation {src.activation_days} + production {src.production_days} working days, "
                                  f"+ transit {src.transit_days} + inspection {plant.inspection_days} days"
                                  + (f"; {calendar_note}" if calendar_note else "")})
    available, allocs, cap_note = pool_capacity_available(db, src.pool)
    if available is None:
        alt_flags.append({"name": f"Capacity {src.site.code}", "status": "unknown", "note": cap_note})
    elif cap_note:
        alt_flags.append({"name": f"Capacity {src.site.code}", "status": "assumed", "note": cap_note})
    else:
        alt_flags.append({"name": f"Capacity {src.site.code}",
                          "status": "confirmed" if src.pool and src.pool.verified else "assumed",
                          "note": f"pool {src.pool.code}: {src.pool.capacity_units:g} per {src.pool.period_days}d"})
    if src.premium_per_unit is None:
        alt_flags.append({"name": f"Premium {src.site.code}", "status": "unknown", "note": "no premium recorded - cost shown as $0"})
    return {
        "type": "alternate", "source_id": src.id, "site_id": src.site_id, "site_code": src.site.code,
        "requested_qty": float(req.get("qty") or req.get("requested_qty") or 0),
        "arrival_date": arrival.isoformat() if arrival else None, "calendar_note": calendar_note,
        "closures": closures,
        "capacity_available": available, "capacity_allocations": allocs, "capacity_note": cap_note,
        "pool_id": src.capacity_pool_id,
        "approved_for_plant": src.plant_id == plant.id and src.part_id == part.id and src.approval_status == "approved",
        "approval_status": src.approval_status,
        "revision_ok": src.approved_revision == part.current_revision, "approved_revision": src.approved_revision,
        "premium_per_unit": src.premium_per_unit or 0.0, "freight_cost": src.freight_cost or 0.0,
        "min_order_qty": src.min_order_qty, "order_multiple": src.order_multiple,
        "flags": alt_flags,
    }


def _freeze_response(db, r: dict, part: Part, plant: Plant, start: date, horizon: int) -> dict:
    t = r.get("type")
    if t not in RESPONSE_TYPES:
        raise ValueError(f"unknown response type {t!r}")
    if t == "alternate":
        src = db.get(ApprovedSource, int(r["source_id"]))
        if src is None:
            raise ValueError("alternate source not found")
        return _freeze_alternate(db, src, part, plant, start, r)
    if t == "transfer":
        donor = db.get(Plant, int(r["from_plant_id"]))
        if donor is None or donor.id == plant.id:
            raise ValueError("transfer needs a different plant to send stock")
        din = gather_inputs(db, part.id, donor.id, start, horizon)
        days = int(r.get("transfer_days") if r.get("transfer_days") is not None else 2)
        return {"type": "transfer", "from_plant_id": donor.id, "from_plant_code": donor.code,
                "requested_qty": float(r.get("qty") or 0), "transfer_days": days,
                "freight_cost": float(r.get("freight_cost") or 0),
                "donor": {k: din[k] for k in ("opening_usable", "demand", "receipts", "flags")},
                "flags": [{"name": f"Transfer from {donor.code}", "status": "assumed",
                           "note": f"{plural(days, 'day')} door to door; already-inspected stock, no inspection at receipt"}]}
    if t == "expedite":
        po = db.get(POLine, int(r["po_line_id"]))
        if po is None or po.part_id != part.id or po.plant_id != plant.id or po.status != "open":
            raise ValueError("expedite needs an open PO line for this part at this plant")
        new_dock = date.fromisoformat(str(r["new_dock_date"]))
        new_usable = usable_date_for(POLine(commit_date=new_dock, arrival_time=po.arrival_time), plant)
        return {"type": "expedite", "po_line_id": po.id, "ref": f"{po.po_number}/{po.line_number}",
                "site_id": po.site_id, "site_code": po.site.code if po.site else None,
                "qty": to_base_qty(part, po.qty, po.uom), "old_dock_date": _iso(po.commit_date),
                "new_dock_date": new_dock.isoformat(), "new_usable_date": new_usable.isoformat(),
                "cost": float(r.get("cost") or 0),
                "flags": [{"name": f"Expedite {po.po_number}/{po.line_number}", "status": "assumed",
                           "note": f"supplier to ship by {day(new_dock)} instead of {day(po.commit_date)} - not yet confirmed"}]}
    lot = db.get(InventoryLot, int(r["lot_id"]))
    if lot is None or lot.part_id != part.id or lot.plant_id != plant.id or lot.status not in ("hold", "quarantine"):
        raise ValueError("lot release needs a lot on hold for this part at this plant")
    rel = date.fromisoformat(str(r["release_date"])) if r.get("release_date") else lot.expected_release_date
    reason = (r.get("reason") or "").strip()
    return {"type": "lot_release", "lot_id": lot.id, "lot_number": lot.lot_number, "qty": lot.qty,
            "hold_reason": lot.hold_reason, "release_date": _iso(rel), "reason": reason,
            "cost": float(r.get("cost") or 0),
            "flags": [{"name": f"Lot {lot.lot_number} release", "status": "unknown" if rel is None else "assumed",
                       "note": ("release date unknown" if rel is None else f"assumed released and usable {rel}")
                               + (f"; {reason}" if reason else "")}]}


def freeze_outage_scenario(db: Session, incident: Incident, part_id: int, plant_id: int, req: dict) -> dict:
    start = date.fromisoformat(req["start_date"]) if req.get("start_date") else today()
    horizon = int(req.get("horizon_days") or 14)
    frozen = gather_inputs(db, part_id, plant_id, start, horizon)
    plant = db.get(Plant, plant_id)
    part = db.get(Part, part_id)

    outages = []
    for site in incident_sites(db, incident):
        src = db.scalars(select(ApprovedSource).where(
            ApprovedSource.part_id == part_id, ApprovedSource.plant_id == plant_id,
            ApprovedSource.site_id == site["site_id"])).first()
        outages.append({
            "site_id": site["site_id"], "site_code": site["site_code"], "start": incident.start_date.isoformat(),
            "expected_restart": site["expected_restart"], "production_days": site["restart_to_ship_days"],
            "transit_days": (src.transit_days if src and src.transit_days is not None else 0),
            "inspection_days": plant.inspection_days, "capacity_pct": site["capacity_pct"],
        })
    frozen["outages"] = outages
    frozen["restored"] = {r["ref"]: r["reason"] for r in req.get("restored_receipts", []) if r.get("reason")}
    frozen["reschedule_blocked"] = bool(req.get("reschedule_blocked_to_recovery", False))

    rate = req.get("shortage_cost_per_unit_day")
    frozen["shortage_rate"] = {"value": float(rate), "status": "assumed", "note": "planner-entered"} if rate is not None \
        else ({"value": part.shortage_cost_per_unit_day, "status": "confirmed", "note": "from part master"}
              if part.shortage_cost_per_unit_day is not None else {"value": None, "status": "unknown", "note": ""})

    responses = list(req.get("responses") or [])
    if req.get("alternate_source_id"):  # single-alternate form of the request
        responses.insert(0, {"type": "alternate", "source_id": req["alternate_source_id"],
                             "qty": req.get("requested_qty"), "arrival_date": req.get("arrival_date")})
    frozen["responses"] = [_freeze_response(db, r, part, plant, start, horizon) for r in responses]
    return frozen


def _outages(frozen: dict) -> list[dict]:
    return frozen.get("outages") or [frozen["outage"]]  # scenarios saved before multi-site incidents


def _responses(frozen: dict) -> list[dict]:
    if "responses" in frozen:
        return frozen["responses"]
    alt = frozen.get("alternate")  # scenarios saved before combined responses
    return [{**alt, "type": "alternate"}] if alt else []


def _resp_label(r: dict) -> str:
    return {"alternate": lambda: f"{r['site_code']}", "transfer": lambda: f"transfer from {r['from_plant_code']}",
            "expedite": lambda: f"expedite {r['ref']}", "lot_release": lambda: f"release lot {r['lot_number']}"}[r["type"]]()


def _apply_responses(resp_list: list[dict], kept: list[E.Receipt], blocked_refs: set[str], start: date,
                     horizon: int, shared_pools: bool) -> tuple[list[E.Receipt], list[dict]]:
    """Add the responses' receipts to the post-outage receipts. Returns (receipts, per-response details).
    With shared_pools, alternates drawing on the same capacity pool share what is left of it."""
    receipts = list(kept)
    pool_left: dict = {}
    out = []
    for r in resp_list:
        t = r["type"]
        info = {"type": t, "label": _resp_label(r), "flags": [], "limited_by": [], "usable_qty": 0.0,
                "cost_before_freight": 0.0, "freight_cost": 0.0, "cost_total": 0.0}
        if t == "alternate":
            info.update(site_code=r["site_code"], source_id=r["source_id"], pool_id=r.get("pool_id"),
                        requested_qty=r["requested_qty"], arrival_date=r["arrival_date"],
                        calendar_note=r.get("calendar_note", ""), premium_per_unit=r["premium_per_unit"])
            if r["arrival_date"] is None:
                info["error"] = "arrival date cannot be calculated: lead-time data missing"
                out.append(info)
                continue
            cap = r["capacity_available"]
            if shared_pools and r.get("pool_id") is not None and cap is not None:
                cap = min(cap, pool_left.get(r["pool_id"], cap))
            offer = E.AlternateOffer(r["source_id"], r["site_id"], r["requested_qty"],
                                     date.fromisoformat(r["arrival_date"]), cap, r["approved_for_plant"],
                                     r["revision_ok"], r["premium_per_unit"], r["freight_cost"], r["capacity_note"],
                                     r.get("min_order_qty"), r.get("order_multiple"))
            sized = E.size_alternate(offer)
            if shared_pools and r.get("pool_id") is not None and cap is not None:
                pool_left[r["pool_id"]] = cap - sized.usable_qty
            info.update(usable_qty=sized.usable_qty, ordered_qty=sized.ordered_qty, excess=sized.excess_over_request,
                        limited_by=sized.limited_by, flags=sized.flags, capacity_available=cap,
                        cost_before_freight=sized.incremental_cost_before_freight, freight_cost=sized.freight_cost,
                        cost_total=sized.incremental_cost_total)
            if sized.usable_qty > 0:
                receipts.append(E.Receipt(ref=f"ALT-{r['site_code']}", qty=sized.usable_qty, usable_date=offer.arrival_date,
                                          site_id=r["site_id"], kind="alternate"))
        elif t == "transfer":
            d = r["donor"]
            have = d["opening_usable"]
            want = r["requested_qty"]
            arrive = start + timedelta(days=r["transfer_days"])
            info.update(from_plant_code=r["from_plant_code"], requested_qty=want, arrival_date=arrive.isoformat(),
                        freight_cost=r["freight_cost"], cost_total=r["freight_cost"])
            if have is None:
                info["error"] = f"{r['from_plant_code']} has no inventory snapshot - stock to send is unknown"
                out.append(info)
                continue
            qty = min(want, max(have, 0.0))
            if qty < want:
                info["limited_by"].append(f"{r['from_plant_code']} has only {max(have, 0):g} usable")
            dem = {date.fromisoformat(k): v for k, v in d["demand"].items()}
            drec = _receipts(d["receipts"])
            before = E.project("donor", start, horizon, have, dem, drec)
            after = E.project("donor after transfer", start, horizon, have - qty, dem, drec)
            info.update(usable_qty=qty, donor_first_shortage_before=_iso(before.first_shortage_date),
                        donor_first_shortage_after=_iso(after.first_shortage_date),
                        donor_backlog_after=after.ending_backlog)
            if after.first_shortage_date and after.first_shortage_date != before.first_shortage_date:
                info["flags"].append(f"{r['from_plant_code']} would then run short on {day(after.first_shortage_date)} "
                                     + (f"({after.ending_backlog:g} still short by day {horizon})" if after.ending_backlog
                                        else f"(recovers by day {horizon})"))
            if qty > 0:
                receipts.append(E.Receipt(ref=f"XFER-{r['from_plant_code']}", qty=qty, usable_date=arrive, kind="transfer",
                                          note=f"transfer from {r['from_plant_code']}"))
        elif t == "expedite":
            info.update(ref=r["ref"], requested_qty=r["qty"], arrival_date=r["new_usable_date"],
                        old_dock_date=r["old_dock_date"], new_dock_date=r["new_dock_date"],
                        cost_before_freight=r["cost"], cost_total=r["cost"])
            if r["ref"] in blocked_refs:
                info["error"] = f"{r['ref']} is from a site that is down - it cannot be expedited"
                out.append(info)
                continue
            idx = next((i for i, x in enumerate(receipts) if x.ref == r["ref"]), None)
            if idx is None:
                info["error"] = f"{r['ref']} is not an open receipt in this projection"
                out.append(info)
                continue
            old = receipts[idx]
            new_date = date.fromisoformat(r["new_usable_date"])
            if new_date >= old.usable_date:
                info["flags"].append("new date is not earlier than the current one")
            receipts[idx] = E.Receipt(**{**old.__dict__, "usable_date": new_date, "kind": "expedite",
                                         "note": f"expedited from dock {r['old_dock_date']} to {r['new_dock_date']}"})
            info["usable_qty"] = old.qty
        elif t == "lot_release":
            info.update(lot_number=r["lot_number"], requested_qty=r["qty"], arrival_date=r["release_date"],
                        cost_before_freight=r["cost"], cost_total=r["cost"])
            if r["release_date"] is None:
                info["error"] = f"lot {r['lot_number']} has no expected release date - enter one to count it"
                out.append(info)
                continue
            info["usable_qty"] = r["qty"]
            receipts.append(E.Receipt(ref=f"LOT-{r['lot_number']}", qty=r["qty"],
                                      usable_date=date.fromisoformat(r["release_date"]), kind="lot_release",
                                      note=f"held lot released ({r.get('hold_reason') or 'hold'})"))
        if info.get("arrival_date"):
            info["arrival_day"] = (date.fromisoformat(info["arrival_date"]) - start).days + 1
            info["arrives_after_horizon"] = info["arrival_day"] > horizon
        out.append(info)
    return receipts, out


def compute_outage_scenario(frozen: dict) -> dict:
    """Pure function of the frozen inputs -> reproducible."""
    start = date.fromisoformat(frozen["start_date"])
    horizon = frozen["horizon_days"]
    opening = frozen["opening_usable"] if frozen["opening_usable"] is not None else 0.0
    demand = _demand(frozen)
    receipts = _receipts(frozen["receipts"])
    flags = [E.InputFlag(**f) for f in frozen["flags"]]
    base_assumptions = [
        f"Day 1 = {start.isoformat()}; horizon {horizon} days; quantities in {frozen['part']['uom']}",
        "Receipts count at start of their usable day (dock date + plant inspection; after daily cutoff -> next day)",
        "Unmet demand is carried forward as backlog; ending backlog is not a sum of daily shortages",
    ] + frozen.get("notes", [])

    normal = E.project("Normal supply", start, horizon, opening, demand, receipts, base_assumptions)

    kept, blocked = receipts, []
    out_assump = list(base_assumptions)
    first_usable = []
    for o in _outages(frozen):
        outage = E.Outage(site_id=o["site_id"], start=date.fromisoformat(o["start"]),
                          expected_restart=date.fromisoformat(o["expected_restart"]) if o["expected_restart"] else None,
                          production_days=o["production_days"], transit_days=o["transit_days"],
                          inspection_days=o["inspection_days"], capacity_pct=o.get("capacity_pct", 0) or 0)
        kept, b = E.apply_outage(kept, outage, frozen.get("restored"))
        blocked += b
        fu = outage.first_usable_receipt
        first_usable.append({"site_id": o["site_id"], "site_code": o.get("site_code"), "expected_restart": o["expected_restart"],
                             "first_usable_receipt": fu.isoformat() if fu else None,
                             "capacity_pct": outage.capacity_pct})
        name = o.get("site_code") or f"site {o['site_id']}"
        out_assump.append(
            f"{name}: restart {o['expected_restart'] or 'UNKNOWN'}; first usable receipt "
            f"{fu.isoformat() if fu else 'UNKNOWN'} (restart + {o['production_days']}d production + "
            f"{o['transit_days']}d transit + {o['inspection_days']}d inspection)"
            + (f"; ships {outage.capacity_pct:g}% of normal until then" if outage.capacity_pct else "; fully down until then"))
        if o["expected_restart"] is None:
            flags.append(E.InputFlag(f"Restart date {name}", "unknown", "all its receipts in horizon blocked"))
        if frozen.get("reschedule_blocked") and fu:
            for x in b:
                kept.append(E.Receipt(ref=x["ref"] + "-R", qty=x["qty"], usable_date=fu, site_id=o["site_id"],
                                      kind="recovery", note="blocked qty rescheduled to first usable receipt"))
    out_assump.append("In-transit shipments from a site that is down are blocked unless the planner verifies and restores them")
    out_assump.append("Blocked PO quantity rescheduled to the first usable post-restart receipt"
                      if frozen.get("reschedule_blocked") else
                      "Blocked PO quantity is NOT rescheduled within the horizon unless a revised commitment is entered")
    outage_proj = E.project("Outage", start, horizon, opening, demand, kept, out_assump)
    outage_proj.receipts_excluded = blocked + outage_proj.receipts_excluded
    blocked_refs = {x["ref"] for x in blocked if x["qty"] > 0}

    rate = (frozen.get("shortage_rate") or {}).get("value")
    rate_info = frozen.get("shortage_rate") or {"value": None, "status": "unknown"}

    def costed(proj: E.Projection, response_cost: float) -> dict:
        sc = E.shortage_cost(proj, rate)
        total = None if sc["shortage_cost"] is None else round(sc["shortage_cost"] + response_cost, 2)
        return {**sc, "response_cost": round(response_cost, 2), "total_cost": total}

    result = {"normal": {**_summ(normal), **costed(normal, 0)}, "outage": {**_summ(outage_proj), **costed(outage_proj, 0)},
              "alternate": None, "responses": [], "plan": None, "outages": first_usable,
              "blocked_receipts": blocked, "excluded_at_load": frozen.get("receipts_excluded_at_load", []),
              "shortage_rate": rate_info}

    resps = _responses(frozen)
    for r in resps:
        flags += [E.InputFlag(**f) for f in r.get("flags", [])]
    # each response on its own, on top of the outage
    for i, r in enumerate(resps):
        recs, (info,) = _apply_responses([r], kept, blocked_refs, start, horizon, shared_pools=False)
        if "error" in info:
            result["responses"].append({"key": f"r{i}", **info})
            continue
        p = E.project(f"Outage + {info['label']}", start, horizon, opening, demand, recs,
                      out_assump + [f"Response: {info['label']} - {info['usable_qty']:g} units usable {info.get('arrival_date')}"])
        result["responses"].append({"key": f"r{i}", **info, **_summ(p), **costed(p, info["cost_total"]),
                                    "remaining_shortage": p.ending_backlog, "label": info["label"]})
    # all responses together: the plan
    if len(resps) > 1:
        recs, infos = _apply_responses(resps, kept, blocked_refs, start, horizon, shared_pools=True)
        ok = [x for x in infos if "error" not in x]
        cost = sum(x["cost_total"] for x in ok)
        p = E.project("Combined plan", start, horizon, opening, demand, recs,
                      out_assump + [f"Plan: {x['label']} - {x['usable_qty']:g} units usable {x.get('arrival_date')}" for x in ok]
                      + ["Alternates on the same capacity pool share what is left of it, in the order listed"])
        result["plan"] = {"key": "plan", "label": "Combined plan", "parts": infos, **_summ(p), **costed(p, cost),
                          "remaining_shortage": p.ending_backlog}

    # backwards-compatible single-alternate block (first alternate, on its own)
    first_alt = next((x for x in result["responses"] if x["type"] == "alternate"), None)
    if first_alt is not None:
        if "error" in first_alt:
            result["alternate"] = {"error": "Alternate arrival date cannot be calculated: lead-time data missing",
                                   "flags": next(r for r in resps if r["type"] == "alternate")["flags"]}
        else:
            fr = next(r for r in resps if r["type"] == "alternate")
            result["alternate"] = {**first_alt, "capacity_allocations": fr.get("capacity_allocations", []),
                                   "incremental_cost_before_freight": first_alt["cost_before_freight"],
                                   "incremental_cost_total": first_alt["cost_total"]}

    # cost comparison and the recommended option
    options = [("outage", "Do nothing (outage)", result["outage"])] + \
        [(x["key"], f"Outage + {x['label']}", x) for x in result["responses"] if "error" not in x] + \
        ([("plan", "Combined plan", result["plan"])] if result["plan"] else [])
    rows = [{"key": k, "label": lbl, "ending_backlog": o["ending_backlog"], "first_shortage_date": o["first_shortage_date"],
             "backlog_unit_days": o["backlog_unit_days"], "response_cost": o["response_cost"],
             "shortage_cost": o["shortage_cost"], "total_cost": o["total_cost"]} for k, lbl, o in options]
    if rate is not None:
        best = min(rows, key=lambda x: (x["total_cost"], x["ending_backlog"]))
        basis = "lowest total cost (response cost + cost of being short)"
    else:
        best = min(rows, key=lambda x: (x["ending_backlog"], x["backlog_unit_days"], x["response_cost"]))
        basis = "least shortage, then lowest response cost (cost of being short is unknown)"
        flags.append(E.InputFlag("Cost of being short", "unknown", "set it on the part or in the scenario to compare total cost"))
    result["costs"] = {"rate_per_unit_day": rate, "rate_status": rate_info.get("status"), "options": rows,
                       "best": best["key"] if len(rows) > 1 else None, "basis": basis}
    if rate is not None and rate_info.get("status") == "assumed":
        flags.append(E.InputFlag("Cost of being short", "assumed", f"${rate:g} per unit per day, planner-entered"))
    result["confidence"] = E.confidence(flags)
    return result


def _summ(p: E.Projection) -> dict:
    d = p.to_dict()
    return d


# --------------------------------------------------------------------------- incident impact

def incident_impact(db: Session, incident: Incident) -> dict:
    """Parts and plants buying from any site the incident hits."""
    hit = {x["site_id"]: x for x in incident_sites(db, incident)}
    sources = db.scalars(select(ApprovedSource).where(ApprovedSource.site_id.in_(list(hit)))).all()
    rows = []
    seen_pairs: dict = {}
    for s in sources:
        alts = db.scalars(select(ApprovedSource).where(
            ApprovedSource.part_id == s.part_id, ApprovedSource.plant_id == s.plant_id,
            ApprovedSource.site_id.not_in(list(hit)))).all()
        open_pos = db.scalars(select(POLine).where(
            POLine.part_id == s.part_id, POLine.plant_id == s.plant_id,
            POLine.site_id.in_(list(hit)), POLine.status == "open")).all()
        pair = (s.part_id, s.plant_id)
        if pair in seen_pairs:  # the same part/plant buys from two hit sites: one row, both sites
            r = seen_pairs[pair]
            r["hit_sites"].append(s.site.code)
            continue
        inv = latest_inventory(db, s.part_id, s.plant_id)
        lots = held_lots(db, s.part_id, s.plant_id)
        r = {
            "source_id": s.id, "part_id": s.part_id, "part_number": s.part.part_number,
            "description": s.part.description, "criticality": s.part.criticality,
            "plant_id": s.plant_id, "plant_code": s.plant.code, "role": s.role,
            "site_code": s.site.code, "hit_sites": [s.site.code],
            "capacity_pct": hit[s.site_id]["capacity_pct"],
            "usable_stock": inv.usable_qty if inv else None, "inventory_as_of": inv.as_of.isoformat() if inv else None,
            "held_qty": sum(x.qty for x in lots),
            "single_sourced": len(alts) == 0,
            "alternates": [{"source_id": a.id, "site_code": a.site.code, "site_name": a.site.name,
                            "approval_status": a.approval_status, "approved_revision": a.approved_revision,
                            "incomplete": _incomplete_fields(a)} for a in alts],
            "open_po_lines": [_po_dict(p) for p in open_pos],
            "buyer": s.buyer,
        }
        seen_pairs[pair] = r
        rows.append(r)
    rows.sort(key=lambda r: (r["criticality"], r["part_number"], r["plant_code"]))
    return {"affected": rows,
            "sites": [x["site_code"] for x in hit.values()],
            "plants": sorted({r["plant_code"] for r in rows}),
            "parts": sorted({r["part_number"] for r in rows}),
            "open_po_line_count": sum(len(r["open_po_lines"]) for r in rows)}


def _incomplete_fields(src: ApprovedSource) -> list[str]:
    """Inputs the scenario and backup checks need. Alternates need activation,
    capacity and premium; a primary needs lead time and revision."""
    alt = src.role != "primary"
    fields = ("activation_days", "production_days", "transit_days", "approved_revision", "premium_per_unit") if alt \
        else ("production_days", "transit_days", "approved_revision")
    missing = [f for f in fields if getattr(src, f) is None]
    if alt and src.capacity_pool_id is None:
        missing.append("capacity")
    if src.tooling_status == "unknown":
        missing.append("tooling_status")
    return missing


def _po_dict(p: POLine) -> dict:
    return {"id": p.id, "ref": f"{p.po_number}/{p.line_number}", "qty": p.qty, "uom": p.uom,
            "original_commit_date": _iso(p.original_commit_date), "previous_commit_date": _iso(p.previous_commit_date),
            "commit_date": _iso(p.commit_date), "confirmed": p.confirmed, "in_transit": p.in_transit,
            "buyer": p.buyer, "site_code": p.site.code if p.site else None, "status": p.status,
            "part_number": p.part.part_number if p.part else None, "plant_code": p.plant.code if p.plant else None}


def _iso(d):
    return d.isoformat() if d else None


# --------------------------------------------------------------------------- backup readiness

def backup_readiness_for(db: Session, part_id: int, plant_id: int, backup_source_id: int | None = None,
                         horizon: int = 28, start: date | None = None) -> dict:
    start = start or today()
    plant = db.get(Plant, plant_id)
    part = db.get(Part, part_id)
    srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == part_id,
                                                   ApprovedSource.plant_id == plant_id)).all()
    primary = next((s for s in srcs if s.role == "primary"), None)
    backups = [s for s in srcs if s.role != "primary"]
    if backup_source_id:
        backups = [s for s in backups if s.id == backup_source_id]
    frozen = gather_inputs(db, part_id, plant_id, start, horizon)
    other = [r for r in _receipts(frozen["receipts"]) if not primary or r.site_id != primary.site_id]
    opening = frozen["opening_usable"] or 0.0
    base = {"part_id": part_id, "part_number": part.part_number, "criticality": part.criticality,
            "plant_id": plant_id, "plant_code": plant.code, "start_date": start.isoformat(),
            "horizon_days": horizon, "primary_site": primary.site.code if primary else None,
            "opening_usable": frozen["opening_usable"], "input_flags": frozen["flags"]}
    if not backups:
        return {**base, "status": "no backup", "backups": [],
                "message": "No alternate source approved for this part at this plant"}
    out = []
    for b in backups:
        unknown = [k for k in ("activation_days", "production_days", "transit_days") if getattr(b, k) is None]
        v = set(b.verified_fields or [])
        spec = E.BackupSpec(
            activation_days=b.activation_days or 0, production_days=b.production_days or 0,
            transit_days=b.transit_days or 0, inspection_days=plant.inspection_days or 0,
            tooling_ready=b.tooling_status == "ready", tooling_lead_days=b.tooling_lead_days or 0,
            revision_match=b.approved_revision == part.current_revision,
            requalification_days=b.requalification_days or 0,
            committed_capacity=b.pool.capacity_units if b.pool else None,
            verified={"activation_days": "activation_days" in v, "production_days": "production_days" in v,
                      "transit_days": "transit_days" in v, "inspection_days": True,
                      "tooling_ready": "tooling_status" in v, "revision_match": b.approved_revision is not None,
                      "committed_capacity": bool(b.pool and b.pool.verified)})
        r = E.backup_readiness(start, horizon, opening, _demand(frozen), other, spec)
        r["source_id"] = b.id
        r["site_code"] = b.site.code
        r["site_name"] = b.site.name
        r["approval_status"] = b.approval_status
        r["unknown_inputs"] = unknown
        if unknown:
            # lead time unknown is not zero: do not report an arrival day or a gap we cannot calculate
            r["status"] = "unknown"
            for k in ("earliest_backup_usable_date", "earliest_backup_usable_day", "time_to_recover_days",
                      "uncovered_days", "uncovered_from",
                      "uncovered_to", "units_short_before_backup", "gating_constraint"):
                r[k] = None
            r["what_would_close_gap"] = [c for c in r["what_would_close_gap"] if not c.startswith(("Cut backup", "Hold "))]
            r["what_would_close_gap"].insert(0, f"Record missing lead-time inputs: {', '.join(unknown)}")
            for i in r["inputs"]:
                if i["key"] in unknown:
                    i["value"], i["status"] = None, "unknown"
        if b.approval_status != "approved":
            r["what_would_close_gap"].insert(0, f"Backup approval status is '{b.approval_status}' - complete approval")
        r["compliance_blocked"] = b.site.supplier.compliance_status == "blocked"
        if r["compliance_blocked"]:
            r["what_would_close_gap"].insert(0, f"{b.site.supplier.name} is blocked by compliance screening: "
                                                "this backup cannot be used until that is resolved")
        out.append(r)
    return {**base, "status": out[0]["status"], "backups": out}


# --------------------------------------------------------------------------- exceptions

def _owner_for(db: Session, part_id: int, plant_id: int) -> str:
    s = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == part_id,
                                                ApprovedSource.plant_id == plant_id,
                                                ApprovedSource.role == "primary")).first()
    return (s.buyer if s and s.buyer else "unassigned")


def daily_exceptions(db: Session, horizon: int = 28) -> dict:
    t = today()
    out: list[dict] = []
    parts = {p.id: p for p in db.scalars(select(Part)).all()}
    plants = {p.id: p for p in db.scalars(select(Plant)).all()}
    crit_rank = {"A": 0, "B": 1, "C": 2}

    # part/plant combinations in scope: anything with demand, inventory or sources
    combos = set()
    for row in db.execute(select(DemandLine.part_id, DemandLine.plant_id).distinct()):
        combos.add(tuple(row))
    for row in db.execute(select(ApprovedSource.part_id, ApprovedSource.plant_id).distinct()):
        combos.add(tuple(row))

    base_cache: dict = {}

    def base_proj(pid, plid):
        if (pid, plid) not in base_cache:
            fr = gather_inputs(db, pid, plid, t, horizon)
            p = E.project("current", t, horizon, fr["opening_usable"] or 0, _demand(fr), _receipts(fr["receipts"]))
            base_cache[(pid, plid)] = (fr, p)
        return base_cache[(pid, plid)]

    def ex(**kw):
        part = parts[kw["part_id"]]
        plant = plants[kw["plant_id"]]
        kw.setdefault("owner", _owner_for(db, part.id, plant.id))
        kw.update(part_number=part.part_number, part_description=part.description,
                  criticality=part.criticality, plant_code=plant.code)
        out.append(kw)

    # --- projected shortages
    for pid, plid in combos:
        fr, p = base_proj(pid, plid)
        if p.first_shortage_date:
            sev = "high" if parts[pid].criticality == "A" else "medium"
            uom = parts[pid].uom
            extra: dict = {"data_gap": None, "forecast_only": False, "firm_shortage_date": None}
            title = f"Projected shortage on {day(p.first_shortage_date)} (day {p.first_shortage_day})"
            what = f"Backlog {p.ending_backlog:g} {uom} at end of {horizon}-day horizon"
            if fr.get("forecast_in_demand"):
                fp = E.project("firm", t, horizon, fr["opening_usable"] or 0,
                               {date.fromisoformat(k): v for k, v in fr["demand_firm"].items()}, _receipts(fr["receipts"]))
                extra["firm_shortage_date"] = _iso(fp.first_shortage_date)
                if fp.first_shortage_date is None:
                    # short only against forecast: real, but less urgent than a firm customer order
                    extra["forecast_only"] = True
                    sev = "medium" if sev == "high" else "low"
                    title = f"Projected shortage on {day(p.first_shortage_date)} against forecast only"
                    what += "; firm customer orders are covered"
                else:
                    what += f"; firm orders short from {day(fp.first_shortage_date)} ({fp.ending_backlog:g} {uom})"
            if fr["opening_usable"] is None:
                # with no stock count the shortage may not be real: fix the data before acting on it
                extra["data_gap"] = "no stock count on record"
                title = f"Possible shortage on {day(p.first_shortage_date)}: no stock count on record"
                what = ("Stock is unknown and counted as zero, so this may not be a real shortage. "
                        "Count the stock or load an inventory snapshot. " + what)
            ex(type="projected_shortage", severity=sev,
               key_date=p.first_shortage_date.isoformat(), part_id=pid, plant_id=plid,
               title=title, what_changed=what,
               shortage_date_now=p.first_shortage_date.isoformat(), shortage_date_before=None,
               moves_shortage=None, impact_units=p.ending_backlog, **extra,
               record={"entity": "part_plant", "id": f"{pid}-{plid}", "link": f"/parts/{pid}?plant={plid}"})

    # --- PO changes, late and unconfirmed
    pos = db.scalars(select(POLine).where(POLine.status == "open")).all()
    for po in pos:
        ref = f"{po.po_number}/{po.line_number}"
        rec = {"entity": "po_line", "id": po.id, "link": f"/parts/{po.part_id}?plant={po.plant_id}"}
        if po.previous_commit_date and po.commit_date and po.previous_commit_date != po.commit_date:
            fr, now_p = base_proj(po.part_id, po.plant_id)
            fr_b = gather_inputs(db, po.part_id, po.plant_id, t, horizon, po_overrides={po.id: po.previous_commit_date})
            before = E.project("before", t, horizon, fr_b["opening_usable"] or 0, _demand(fr_b), _receipts(fr_b["receipts"]))
            moved = before.first_shortage_date != now_p.first_shortage_date
            kind = "po_pushed_out" if po.commit_date > po.previous_commit_date else "po_pulled_in"
            ex(type=kind, severity="high" if moved and now_p.first_shortage_date else "medium",
               key_date=(now_p.first_shortage_date or po.commit_date).isoformat(),
               part_id=po.part_id, plant_id=po.plant_id, owner=po.buyer or None,
               title=f"PO {ref} commitment moved {day(po.previous_commit_date)} → {day(po.commit_date)}",
               what_changed=f"Supplier commitment changed from {day(po.previous_commit_date)} to {day(po.commit_date)} "
                            f"(original {day(po.original_commit_date)})",
               previous_commit_date=_iso(po.previous_commit_date), revised_commit_date=_iso(po.commit_date),
               original_commit_date=_iso(po.original_commit_date),
               changed_at=po.commit_changed_at.isoformat() if po.commit_changed_at else None,
               shortage_date_before=_iso(before.first_shortage_date),
               shortage_date_now=_iso(now_p.first_shortage_date), moves_shortage=moved,
               impact_units=now_p.ending_backlog, record=rec)
        if po.commit_date and po.commit_date < t:
            ex(type="po_late", severity="high", key_date=po.commit_date.isoformat(),
               part_id=po.part_id, plant_id=po.plant_id, owner=po.buyer or None,
               title=f"PO {ref} past due (committed {day(po.commit_date)})",
               what_changed=f"{po.qty:g} {po.uom} not received; {(t - po.commit_date).days} days late",
               impact_units=po.qty, moves_shortage=None, record=rec)
        if not po.confirmed and po.commit_date and po.commit_date <= t + timedelta(days=14):
            ex(type="po_unconfirmed", severity="medium", key_date=po.commit_date.isoformat(),
               part_id=po.part_id, plant_id=po.plant_id, owner=po.buyer or None,
               title=f"PO {ref} not confirmed by supplier",
               what_changed=f"Due {day(po.commit_date)}, {po.qty:g} {po.uom}; projection assumes it arrives",
               impact_units=po.qty, moves_shortage=None, record=rec)

    # --- demand increases / pull-ins
    changed = db.scalars(select(DemandLine).where(DemandLine.changed_at.is_not(None),
                                                  DemandLine.demand_date >= t)).all()
    grouped = defaultdict(list)
    for d in changed:
        if d.previous_qty is None or d.qty > d.previous_qty:
            grouped[(d.part_id, d.plant_id)].append(d)
    for (pid, plid), lines in grouped.items():
        fr, now_p = base_proj(pid, plid)
        prev = {d.demand_date: (d.previous_qty or 0.0) for d in lines}
        fr_b = gather_inputs(db, pid, plid, t, horizon, demand_overrides=prev)
        before = E.project("before", t, horizon, fr_b["opening_usable"] or 0, _demand(fr_b), _receipts(fr_b["receipts"]))
        inc = sum(d.qty - (d.previous_qty or 0) for d in lines)
        first = min(d.demand_date for d in lines)
        pulled = any(d.previous_qty in (None, 0) for d in lines)
        moved = before.first_shortage_date != now_p.first_shortage_date
        ex(type="demand_pull_in" if pulled else "demand_increase",
           severity="high" if moved and now_p.first_shortage_date else "medium",
           key_date=(now_p.first_shortage_date or first).isoformat(), part_id=pid, plant_id=plid,
           title=f"Demand up {inc:g} {parts[pid].uom} from {day(first)}",
           what_changed="; ".join(f"{day(d.demand_date)}: {format(d.previous_qty, 'g') if d.previous_qty is not None else 'none'} → {d.qty:g}"
                                  for d in sorted(lines, key=lambda x: x.demand_date)[:5]),
           shortage_date_before=_iso(before.first_shortage_date), shortage_date_now=_iso(now_p.first_shortage_date),
           moves_shortage=moved, impact_units=inc,
           record={"entity": "demand", "id": f"{pid}-{plid}", "link": f"/parts/{pid}?plant={plid}"})

    # --- stale / missing inventory
    for pid, plid in combos:
        inv = latest_inventory(db, pid, plid)
        has_demand = db.scalar(select(func.count()).select_from(DemandLine).where(
            DemandLine.part_id == pid, DemandLine.plant_id == plid, DemandLine.demand_date >= t)) or 0
        if inv is None and has_demand:
            ex(type="inventory_missing", severity="high", key_date=t.isoformat(), part_id=pid, plant_id=plid,
               title="No inventory snapshot - usable stock unknown (not zero)",
               what_changed="Projection treats stock as 0 with low confidence", impact_units=0, moves_shortage=None,
               record={"entity": "inventory", "id": f"{pid}-{plid}", "link": f"/parts/{pid}?plant={plid}"})
        elif inv is not None and (t - inv.as_of).days > STALE_INVENTORY_DAYS:
            ex(type="inventory_stale", severity="medium", key_date=t.isoformat(), part_id=pid, plant_id=plid,
               title=f"Inventory snapshot is {(t - inv.as_of).days} days old",
               what_changed=f"Last snapshot {day(inv.as_of)}: {inv.usable_qty:g} usable", impact_units=0,
               moves_shortage=None,
               record={"entity": "inventory", "id": inv.id, "link": f"/parts/{pid}?plant={plid}"})

    # --- missing sourcing data
    for pid, plid in combos:
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == pid,
                                                       ApprovedSource.plant_id == plid)).all()
        if not srcs:
            ex(type="sourcing_missing", severity="high", key_date=t.isoformat(), part_id=pid, plant_id=plid,
               title="No approved source on record", what_changed="Part has demand but no approved source",
               impact_units=0, moves_shortage=None, owner="unassigned",
               record={"entity": "part", "id": pid, "link": f"/parts/{pid}?plant={plid}"})
            continue
        for s in srcs:
            miss = _incomplete_fields(s)
            if miss:
                ex(type="sourcing_incomplete", severity="low", key_date=t.isoformat(), part_id=pid, plant_id=plid,
                   title=f"Source {s.site.code} ({s.role}) missing: {', '.join(miss)}",
                   what_changed="Scenario and backup checks cannot be fully calculated", impact_units=0,
                   moves_shortage=None, owner=s.buyer or None,
                   record={"entity": "approved_source", "id": s.id, "link": f"/parts/{pid}?plant={plid}"})

    # --- backup readiness gaps for critical parts (the "Monday morning" check)
    for pid, plid in combos:
        if parts[pid].criticality != "A":
            continue
        br = backup_readiness_for(db, pid, plid, horizon=horizon)
        for b in br.get("backups", []):
            if b["status"] == "gap":
                ex(type="backup_gap", severity="high", key_date=b["first_uncovered_date"], part_id=pid, plant_id=plid,
                   title=f"Backup {b['site_code']} too slow: {plural(b['uncovered_days'], 'uncovered day')} if primary fails",
                   what_changed=f"Stock covers to day {b['first_uncovered_day'] - 1}; earliest usable backup receipt "
                                f"day {b['earliest_backup_usable_day']} ({b['gating_constraint']} gating)",
                   impact_units=b["units_short_before_backup"], moves_shortage=None,
                   record={"entity": "approved_source", "id": b["source_id"], "link": f"/parts/{pid}?plant={plid}"})

    # --- expiring qualification evidence
    for q in db.scalars(select(QualificationEvidence).where(
            QualificationEvidence.expiry_date.is_not(None),
            QualificationEvidence.expiry_date <= t + timedelta(days=45))).all():
        site = db.get(SupplierSite, q.site_id)
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.site_id == q.site_id)).all()
        if not srcs:
            continue
        s = srcs[0]
        ex(type="qualification_expiring" if q.expiry_date >= t else "qualification_expired",
           severity="medium" if q.expiry_date >= t else "high", key_date=q.expiry_date.isoformat(),
           part_id=s.part_id, plant_id=s.plant_id,
           title=f"{q.evidence_type} {q.reference} at {site.code} {'expires' if q.expiry_date >= t else 'expired'} {day(q.expiry_date)}",
           what_changed=f"Affects {plural(len(srcs), 'approved source')} at this site", impact_units=0, moves_shortage=None,
           owner=s.buyer or None,
           record={"entity": "qualification", "id": q.id, "link": f"/suppliers/{site.supplier_id}"})

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    for e in out:
        e["owner"] = e.get("owner") or "unassigned"
        e["id"] = f"{e['type']}:{e['record']['entity']}:{e['record']['id']}:{e['part_id']}:{e['plant_id']}"
    out.sort(key=lambda e: (e["key_date"], sev_rank[e["severity"]], crit_rank.get(e["criticality"], 3),
                            -(e.get("impact_units") or 0)))
    return {"as_of": t.isoformat(), "horizon_days": horizon, "exceptions": out, "freshness": data_freshness(db)}


def data_freshness(db: Session) -> dict:
    res = {}
    for ent in ("inventory", "demand", "po_lines", "receipts", "approved_sources", "qualification"):
        last = db.scalar(select(func.max(ImportBatch.committed_at)).where(ImportBatch.entity == ent,
                                                                          ImportBatch.status == "committed"))
        res[ent] = last.isoformat() if last else None
    inv_last = db.scalar(select(func.max(InventorySnapshot.as_of)))
    res["latest_inventory_snapshot"] = inv_last.isoformat() if inv_last else None
    return res


# --------------------------------------------------------------------------- metrics

METRIC_DEFINITIONS = {
    "otd": "On-time delivery vs commitment = receipt lines received inside the tolerance window around the ORIGINAL "
           "supplier commitment date ÷ receipt lines with a commitment date received in the window (by received "
           "date). Lines with no commitment date are excluded and counted separately.",
    "otd_request": "On-time delivery vs request = the same, measured against the date the buyer REQUESTED. It shows "
                   "whether the supplier meets the business need, not just its own promise. Lines with no requested "
                   "date are excluded and counted.",
    "tolerance": "Tolerance window (set per supplier by the buyer): a receipt is on time if it arrives no more than "
                 "the early limit before and no more than the late limit after the date. No early limit = arriving "
                 "early is always on time.",
    "dpm": "Defects per million = defective units found at incoming inspection ÷ units inspected × 1,000,000, "
           "for receipts received in the window. Uninspected receipts are excluded.",
    "lead_time": "Lead time = average calendar days from PO order date to received date, for receipt lines in "
                 "the window with an order date.",
}


def site_metrics(db: Session, site_ids: list[int], window_days: int = 90, months: int = 6,
                 early_days: Optional[int] = None, late_days: int = 0) -> dict:
    """Delivery and quality metrics for the given sites. early_days/late_days: the supplier's
    on-time tolerance window (evaluation.on_time)."""
    from .evaluation import on_time
    t = today()
    recs = db.scalars(select(ReceiptRecord).where(ReceiptRecord.site_id.in_(site_ids))).all()

    def calc(rows):
        c = on_time(rows, "commit_date", early_days, late_days)
        rq = on_time(rows, "requested_date", early_days, late_days)
        inspected = sum(r.inspected_qty for r in rows)
        defects = sum(r.defective_qty for r in rows)
        lts = [(r.received_date - r.order_date).days for r in rows if r.order_date]
        return {
            "otd_pct": c["pct"], "otd_numerator": c["on_time"], "otd_denominator": c["lines"],
            "otd_excluded_no_commit": c["excluded"], "otd_early": c["early"], "otd_late": c["late"],
            "otd_request_pct": rq["pct"], "otd_request_numerator": rq["on_time"],
            "otd_request_denominator": rq["lines"], "otd_request_excluded": rq["excluded"],
            "otd_request_early": rq["early"], "otd_request_late": rq["late"],
            "dpm": round(defects / inspected * 1_000_000) if inspected else None,
            "defective_units": defects, "inspected_units": inspected,
            "lead_time_days": round(sum(lts) / len(lts), 1) if lts else None, "lead_time_lines": len(lts),
        }

    window = [r for r in recs if t - timedelta(days=window_days) < r.received_date <= t]
    trend = []
    for i in range(months - 1, -1, -1):
        y, m = t.year, t.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        ms = date(y, m, 1)
        me = date(y + (m // 12), m % 12 + 1, 1) - timedelta(days=1)
        rows = [r for r in recs if ms <= r.received_date <= me]
        trend.append({"month": ms.strftime("%Y-%m"), **calc(rows)})
    return {"window_days": window_days, "window_start": (t - timedelta(days=window_days - 1)).isoformat(),
            "window_end": t.isoformat(), "current": calc(window), "trend": trend,
            "tolerance": {"early_days": early_days, "late_days": late_days},
            "definitions": METRIC_DEFINITIONS}
