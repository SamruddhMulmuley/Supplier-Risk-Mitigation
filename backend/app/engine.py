"""Pure supply projection engine.

No database access here: every function takes plain inputs and returns plain
results, so a saved scenario can be re-run byte-for-byte from its stored inputs.

Conventions (see README "Calculation rules"):
  * Day 1 is ``start_date``. Opening stock is usable stock at the start of day 1.
  * A receipt counts on its ``usable_date`` (dock date + inspection, already
    shifted a day if it lands after the plant's daily cutoff). It is added
    before that day's demand is subtracted ("start of day").
  * Net position may go negative: that is backlog (unmet demand carried
    forward). Receipts pay down backlog first. Ending backlog is the backlog on
    the last horizon day -- it is never a sum of daily shortfalls.
  * All quantities are in the part's base unit of measure.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import date, timedelta
from typing import Optional
from .text import plural


@dataclass
class Receipt:
    ref: str
    qty: float
    usable_date: date
    site_id: Optional[int] = None
    kind: str = "po"  # po | alternate | transfer | expedite | lot_release | recovery
    in_transit: bool = False
    note: str = ""


@dataclass
class InputFlag:
    name: str
    status: str  # confirmed | assumed | unknown | stale
    note: str = ""


@dataclass
class DayRow:
    day: int
    date: date
    opening: float
    receipts: float
    demand: float
    closing_on_hand: float
    backlog: float
    new_unmet: float


@dataclass
class Projection:
    label: str
    rows: list[DayRow]
    first_shortage_date: Optional[date]
    first_shortage_day: Optional[int]
    ending_backlog: float
    ending_on_hand: float
    peak_backlog: float
    total_receipts: float
    receipts_used: list[Receipt] = field(default_factory=list)
    receipts_excluded: list[dict] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        return _jsonable(d)


def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_jsonable(v) for v in o]
    if isinstance(o, date):
        return o.isoformat()
    return o


def project(
    label: str,
    start_date: date,
    horizon_days: int,
    opening_usable: float,
    demand: dict[date, float],
    receipts: list[Receipt],
    assumptions: Optional[list[str]] = None,
) -> Projection:
    end_date = start_date + timedelta(days=horizon_days - 1)
    used: list[Receipt] = []
    excluded: list[dict] = []
    by_day: dict[date, float] = {}
    seen_refs: set[str] = set()
    for r in receipts:
        if r.ref in seen_refs:
            # Each inbound quantity is counted once, even if supplied twice.
            excluded.append({"ref": r.ref, "qty": r.qty, "reason": "duplicate reference - counted once"})
            continue
        seen_refs.add(r.ref)
        if r.qty <= 0:
            continue
        if r.usable_date < start_date:
            excluded.append({"ref": r.ref, "qty": r.qty,
                             "reason": "usable date before day 1 (past due or already received) - not counted; enter a revised commitment"})
            continue
        if r.usable_date > end_date:
            excluded.append({"ref": r.ref, "qty": r.qty, "reason": "usable after horizon"})
            continue
        by_day[r.usable_date] = by_day.get(r.usable_date, 0.0) + r.qty
        used.append(r)

    rows: list[DayRow] = []
    pos = float(opening_usable)
    first: Optional[date] = None
    first_day: Optional[int] = None
    peak = 0.0
    for i in range(horizon_days):
        d = start_date + timedelta(days=i)
        opening = pos
        rec = by_day.get(d, 0.0)
        dem = float(demand.get(d, 0.0))
        backlog_before = max(-opening, 0.0)
        pos = opening + rec - dem
        backlog = max(-pos, 0.0)
        # demand that went unmet today (not carried-forward backlog)
        new_unmet = max(backlog - max(backlog_before - rec, 0.0), 0.0)
        if pos < 0 and first is None:
            first, first_day = d, i + 1
        peak = max(peak, backlog)
        # opening is the signed net position (negative = backlog carried in)
        rows.append(DayRow(i + 1, d, opening, rec, dem, max(pos, 0.0), backlog, new_unmet))

    return Projection(
        label=label,
        rows=rows,
        first_shortage_date=first,
        first_shortage_day=first_day,
        ending_backlog=max(-pos, 0.0),
        ending_on_hand=max(pos, 0.0),
        peak_backlog=peak,
        total_receipts=sum(r.qty for r in used),
        receipts_used=used,
        receipts_excluded=excluded,
        assumptions=list(assumptions or []),
    )


@dataclass
class Outage:
    site_id: int
    start: date
    expected_restart: Optional[date]  # None = unknown restart
    production_days: int = 0  # restart -> first goods produced and shipped
    transit_days: int = 0
    inspection_days: int = 0
    # Partial outage: share of normal output (0-100) the site still ships while impaired. 0 = fully down.
    capacity_pct: float = 0.0

    @property
    def first_usable_receipt(self) -> Optional[date]:
        """Site restart and first usable receipt are different dates."""
        if self.expected_restart is None:
            return None
        return self.expected_restart + timedelta(
            days=self.production_days + self.transit_days + self.inspection_days)


def apply_outage(receipts: list[Receipt], outage: Outage,
                 restored: dict[str, str] | None = None) -> tuple[list[Receipt], list[dict]]:
    """Remove receipts from the outage site that would become usable between the
    outage start and the first usable post-restart receipt.

    In-transit shipments are blocked by default (conservative) and are only
    restored when the planner verifies them and records a reason in ``restored``.

    Partial outage (capacity_pct > 0): each affected line keeps that share of its
    quantity (rounded down to whole units) on its original date; the rest is blocked.
    """
    restored = restored or {}
    pct = max(0.0, min(float(outage.capacity_pct or 0), 100.0))
    keep: list[Receipt] = []
    blocked: list[dict] = []
    first_ok = outage.first_usable_receipt
    for r in receipts:
        if r.site_id != outage.site_id:
            keep.append(r)
            continue
        in_window = r.usable_date >= outage.start and (first_ok is None or r.usable_date < first_ok)
        if not in_window:
            keep.append(r)
            continue
        if r.ref in restored and r.in_transit:
            keep.append(Receipt(**{**asdict(r), "note": f"restored by planner: {restored[r.ref]}"}))
            continue
        kept_qty = math.floor(r.qty * pct / 100.0) if pct else 0
        if kept_qty > 0:
            keep.append(Receipt(**{**asdict(r), "qty": float(kept_qty),
                                   "note": f"partial supply: site ships {pct:g}% - {kept_qty:g} of {r.qty:g}"}))
        if r.ref in restored:
            reason = "restore requested but shipment is not in transit - still blocked"
        else:
            reason = "blocked by outage" + (" (in transit, unverified)" if r.in_transit else "")
        if pct:
            reason += f"; site still ships {pct:g}%, so {r.qty - kept_qty:g} of {r.qty:g} blocked"
        blocked.append({"ref": r.ref, "qty": r.qty - kept_qty, "usable_date": r.usable_date.isoformat(),
                        "site_id": r.site_id, "reason": reason})
    return keep, blocked


# --------------------------------------------------------------------------- calendars & order rules

@dataclass
class Closure:
    """A supplier site is not producing or shipping (holiday shutdown, maintenance)."""
    start: date
    end: date
    reason: str = ""


def _closed(d: date, closures: list[Closure]) -> Optional[Closure]:
    for c in closures:
        if c.start <= d <= c.end:
            return c
    return None


def add_working_days(start: date, days: int, closures: list[Closure]) -> tuple[date, list[str]]:
    """Date work of ``days`` working days that starts on ``start`` is finished and
    can ship. Closed days do not count, and nothing ships on a closed day.
    Without closures this is simply start + days."""
    d, done, hit = start, 0, []
    for _ in range(3660):  # safety bound: 10 years
        if done >= max(days, 0):
            break
        c = _closed(d, closures)
        if c is None:
            done += 1
        elif c.reason not in hit:
            hit.append(c.reason or f"closed {c.start}-{c.end}")
        d += timedelta(days=1)
    for _ in range(3660):
        c = _closed(d, closures)
        if c is None:
            break
        if (c.reason or "") not in hit:
            hit.append(c.reason or f"closed {c.start}-{c.end}")
        d += timedelta(days=1)
    return d, hit


def order_quantity(requested: float, min_order_qty: Optional[float], order_multiple: Optional[float]) -> tuple[float, list[str]]:
    """Round a requested quantity up to the supplier's minimum order and order multiple."""
    notes: list[str] = []
    q = float(requested or 0)
    if q <= 0:
        return 0.0, notes
    if min_order_qty and q < min_order_qty:
        notes.append(f"raised to minimum order {min_order_qty:g}")
        q = float(min_order_qty)
    if order_multiple and order_multiple > 0 and abs(q / order_multiple - round(q / order_multiple)) > 1e-9:
        q2 = math.ceil(q / order_multiple) * order_multiple
        notes.append(f"rounded up to a multiple of {order_multiple:g} ({q:g} -> {q2:g})")
        q = float(q2)
    return q, notes


def shortage_cost(p: Projection, rate_per_unit_day: Optional[float]) -> dict:
    """Cost of being short: every unit of backlog costs ``rate`` for every day it is
    outstanding within the horizon (line stoppage, premium freight, penalties).
    Unknown rate -> cost unknown (None), never zero."""
    unit_days = sum(r.backlog for r in p.rows)
    return {"backlog_unit_days": unit_days,
            "shortage_cost": None if rate_per_unit_day is None else round(unit_days * rate_per_unit_day, 2)}


@dataclass
class AlternateOffer:
    source_id: int
    site_id: int
    requested_qty: float
    arrival_date: date  # first usable date at the buying plant
    capacity_available: Optional[float]  # None = unknown
    approved_for_plant: bool
    revision_ok: bool
    premium_per_unit: float
    freight_cost: float = 0.0
    capacity_note: str = ""
    min_order_qty: Optional[float] = None
    order_multiple: Optional[float] = None


@dataclass
class AlternateResult:
    usable_qty: float
    limited_by: list[str]
    incremental_cost_before_freight: float
    freight_cost: float
    incremental_cost_total: float
    flags: list[str]
    ordered_qty: float = 0.0
    excess_over_request: float = 0.0


def size_alternate(offer: AlternateOffer) -> AlternateResult:
    limited: list[str] = []
    flags: list[str] = []
    qty, order_notes = order_quantity(offer.requested_qty, offer.min_order_qty, offer.order_multiple)
    flags += order_notes
    if not offer.approved_for_plant:
        limited.append("not approved for this part at this plant (approval scope)")
        qty = 0
    if not offer.revision_ok:
        limited.append("approved revision does not match current part revision")
        qty = 0
    if offer.capacity_available is None:
        flags.append("capacity unknown - quantity assumed, verify with supplier")
    elif qty > offer.capacity_available:
        cap = max(offer.capacity_available, 0)
        if offer.order_multiple:
            cap = math.floor(cap / offer.order_multiple) * offer.order_multiple
        if offer.min_order_qty and cap < offer.min_order_qty:
            limited.append(f"capacity {offer.capacity_available:g} is below the minimum order {offer.min_order_qty:g}")
            cap = 0
        else:
            limited.append(f"capacity limited to {cap:g} units")
        qty = cap
    if offer.capacity_note:
        flags.append(offer.capacity_note)
    excess = max(qty - offer.requested_qty, 0) if qty else 0.0
    if excess:
        flags.append(f"{excess:g} units more than requested (order rules) - extra stock, extra cost")
    before = round(qty * offer.premium_per_unit, 2)
    freight = round(offer.freight_cost if qty > 0 else 0.0, 2)
    return AlternateResult(qty, limited, before, freight, round(before + freight, 2), flags, qty, excess)


def confidence(flags: list[InputFlag]) -> dict:
    """Unknown critical inputs -> low; stale or assumed -> medium; else high."""
    level = "high"
    reasons = []
    for f in flags:
        if f.status == "unknown":
            level = "low"
            reasons.append(f"{f.name}: unknown{(' - ' + f.note) if f.note else ''}")
        elif f.status in ("stale", "assumed"):
            if level == "high":
                level = "medium"
            reasons.append(f"{f.name}: {f.status}{(' - ' + f.note) if f.note else ''}")
    return {"level": level, "reasons": reasons, "inputs": [asdict(f) for f in flags]}


@dataclass
class BackupSpec:
    activation_days: int
    production_days: int
    transit_days: int
    inspection_days: int
    tooling_ready: bool
    tooling_lead_days: int
    revision_match: bool
    requalification_days: int
    committed_capacity: Optional[float]
    verified: dict[str, bool] = field(default_factory=dict)


def backup_readiness(start_date: date, horizon_days: int, opening_usable: float,
                     demand: dict[date, float], other_receipts: list[Receipt],
                     spec: BackupSpec) -> dict:
    """Hypothetical: primary site down from day 1. Compare first uncovered day
    with the earliest usable backup receipt."""
    no_backup = project("Primary outage, no backup", start_date, horizon_days,
                        opening_usable, demand, other_receipts)
    gating = {"activation": spec.activation_days}
    if not spec.tooling_ready:
        gating["tooling"] = spec.tooling_lead_days
    if not spec.revision_match:
        gating["requalification (revision)"] = spec.requalification_days
    gate_name = max(gating, key=lambda k: gating[k])
    ready_offset = gating[gate_name]
    offset = ready_offset + spec.production_days + spec.transit_days + spec.inspection_days
    earliest = start_date + timedelta(days=offset)
    earliest_day = offset + 1

    first = no_backup.first_shortage_date
    uncovered_days = 0
    uncovered_from = uncovered_to = None
    units_short_before_backup = 0.0
    if first is not None and earliest > first:
        uncovered_from = first
        uncovered_to = earliest - timedelta(days=1)
        uncovered_days = (earliest - first).days
        for row in no_backup.rows:
            if row.date == uncovered_to:
                units_short_before_backup = row.backlog
        if uncovered_to > no_backup.rows[-1].date:
            units_short_before_backup = no_backup.ending_backlog

    labels = {
        "activation_days": "Activation time", "production_days": "Production lead time",
        "transit_days": "Shipping time", "inspection_days": "Inspection time",
        "tooling_ready": "Tooling access", "revision_match": "Approved part revision",
        "committed_capacity": "Committed capacity",
    }
    inputs = []
    for key, lbl in labels.items():
        inputs.append({"input": lbl, "key": key, "value": getattr(spec, key),
                       "status": "verified" if spec.verified.get(key) else "assumed"})
    closers = []
    if uncovered_days:
        closers.append(f"Cut backup lead time by {plural(uncovered_days, 'day')} (e.g. pre-activate the source)")
        closers.append(f"Hold {units_short_before_backup:g} more units of buffer stock at this plant")
        if not spec.tooling_ready:
            closers.append("Get duplicate tooling at the backup site (removes tooling gate)")
        if not spec.revision_match:
            closers.append("Qualify the current part revision at the backup site")
    for i in inputs:
        if i["status"] == "assumed":
            closers.append(f"Verify '{i['input']}' with the backup supplier")
    weekly = sum(v for d, v in demand.items()) / max(horizon_days, 1) * 7
    if spec.committed_capacity is not None and spec.committed_capacity < weekly:
        closers.append(f"Committed capacity {spec.committed_capacity:g}/wk is below average demand {weekly:g}/wk")

    return {
        # Simchi-Levi's resilience measures: Time-to-Survive = days the plant runs on stock and other
        # receipts if the primary stops today (None = beyond the horizon); Time-to-Recover = days until
        # the backup's first usable receipt. A gap exists when TTR > TTS.
        "time_to_survive_days": (no_backup.first_shortage_day - 1) if first else None,
        "time_to_recover_days": offset,
        "first_uncovered_date": first.isoformat() if first else None,
        "first_uncovered_day": no_backup.first_shortage_day,
        "earliest_backup_usable_date": earliest.isoformat(),
        "earliest_backup_usable_day": earliest_day,
        "gating_constraint": gate_name,
        "uncovered_days": uncovered_days,
        "uncovered_from": uncovered_from.isoformat() if uncovered_from else None,
        "uncovered_to": uncovered_to.isoformat() if uncovered_to else None,
        "units_short_before_backup": units_short_before_backup,
        "status": "gap" if uncovered_days else ("covered" if first else "no shortage in horizon"),
        "inputs": inputs,
        "what_would_close_gap": closers,
        "projection": no_backup.to_dict(),
    }
