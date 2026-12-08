"""AI assistance (Batch 14): plain-English questions, incident summaries for leadership, a
suggested best response, and likely-late PO predictions.

Everything here is worked out inside the app from its own records: no outside AI service is
called and nothing leaves the server. The rules are fixed, so the same question on the same
data gives the same answer, and every statement points to the record it came from.

Late PO prediction
- Each supplier site's history: receipts in the last 365 days, late = received more than the
  supplier's late tolerance after the commitment. Recent receipts count more (a receipt 90 days
  old counts half as much as one today).
- Smoothed toward the overall late rate (as if each site had 8 extra receipts at the average), so
  a site with three receipts doesn't swing to 0% or 100%.
- Adjusted for the line itself: each earlier push-out of its commitment x1.8 on the odds (at most
  two counted), not confirmed by the supplier x1.5, already in transit x0.35. A line from a site
  that is down in an open incident is at least 95%. A line past its commitment is late (100%).
- Bands: high 50% or more, medium 25-49%, low under 25%.
- Typical delay = the median days late of the site's late receipts (overall median if none).
- What it would do: the part's projection re-run with the line moved by the typical delay.
- Back-test: each receipt of the last 180 days predicted with only what was known 7 days before
  its commitment, scored against what happened, next to the plain "everyone is average" guess.
"""
from __future__ import annotations

import math
import re
import statistics
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chain as CH
from . import engine as E
from . import queue
from . import services as S
from .models import (Action, ApprovedSource, Decision, DemandLine, Incident, InventoryLot, POCommitHistory, POLine, Part,
                     Plant, ReceiptRecord, Supplier, SupplierSite, User)
from .text import plural, verb

HALF_LIFE_DAYS = 90
PRIOR_WEIGHT = 8.0
HISTORY_DAYS = 365
DEFAULT_DELAY = 3
PUSH_ODDS, UNCONFIRMED_ODDS, IN_TRANSIT_ODDS = 1.8, 1.5, 0.35
HIGH, MEDIUM = 0.5, 0.25
BACKTEST_DAYS, BACKTEST_LEAD = 180, 7
EXPEDITE_COST_SHARE = 0.10  # assumed expedite cost when none is known: 10% of the line's value
MAX_WINDOW_DAYS = 90


def _d(x: Optional[date]) -> Optional[str]:
    return x.isoformat() if x else None


def _n(x: float) -> str:
    return f"{x:,.0f}" if abs(x - round(x)) < 1e-9 else f"{x:,.1f}"


def _day(x: Optional[date]) -> str:
    return S.day(x) if x else "unknown"


def _money(x: Optional[float]) -> str:
    if x is None:
        return "unknown"
    if abs(x) >= 1_000_000:
        return f"${x / 1_000_000:,.1f}M"
    return f"${x:,.0f}"


def _lc(s: str) -> str:
    """Lower-case the first letter of a sentence used mid-sentence, unless it starts a code (PO-1, PLT-A)."""
    return s[0].lower() + s[1:] if len(s) > 1 and s[1].islower() else s


def _band(p: float) -> str:
    return "high" if p >= HIGH else "medium" if p >= MEDIUM else "low"


# =========================================================================== late PO prediction

def _tolerances(db: Session) -> dict[int, int]:
    return {s.id: (s.supplier.otd_late_days or 0) for s in db.scalars(select(SupplierSite))}


def _stats(rows: list[ReceiptRecord], tol: dict[int, int], asof: date) -> tuple[dict, float, int]:
    """Per site late rate (recency-weighted, smoothed) from receipts known on `asof`."""
    by: dict[int, dict] = {}
    all_w = all_late = 0.0
    delays: list[int] = []
    for r in rows:
        age = (asof - r.received_date).days
        if age < 0 or age > HISTORY_DAYS:
            continue
        w = 0.5 ** (age / HALF_LIFE_DAYS)
        diff = (r.received_date - r.commit_date).days
        late = diff > tol.get(r.site_id, 0)
        s = by.setdefault(r.site_id, {"n": 0, "late": 0, "w": 0.0, "lw": 0.0, "delays": []})
        s["n"] += 1
        s["w"] += w
        all_w += w
        if late:
            s["late"] += 1
            s["lw"] += w
            s["delays"].append(diff)
            all_late += w
            delays.append(diff)
    g = all_late / all_w if all_w else 0.15
    gd = math.ceil(statistics.median(delays)) if delays else DEFAULT_DELAY
    for s in by.values():
        s["rate"] = (s["lw"] + PRIOR_WEIGHT * g) / (s["w"] + PRIOR_WEIGHT)
        s["delay"] = math.ceil(statistics.median(s["delays"])) if s["delays"] else gd
    return by, g, gd


def _odds(p: float) -> float:
    return p / (1 - p)


def _prob(o: float) -> float:
    return o / (1 + o)


def _pushes(db: Session, po: POLine) -> int:
    hist = db.scalars(select(POCommitHistory).where(POCommitHistory.po_line_id == po.id)
                      .order_by(POCommitHistory.recorded_at, POCommitHistory.id)).all()
    n, prev = 0, po.original_commit_date
    for h in hist:
        if h.commit_date and prev and h.commit_date > prev:
            n += 1
        prev = h.commit_date or prev
    if n == 0 and po.commit_date and po.original_commit_date and po.commit_date > po.original_commit_date:
        n = 1
    return n


def _down_sites(db: Session, t: date) -> dict[int, dict]:
    """Sites hit by an open incident: when their output is usable again."""
    out: dict[int, dict] = {}
    for i in db.scalars(select(Incident).where(Incident.status != "closed")):
        for s in S.incident_sites(db, i):
            if s["expected_restart"] is None:
                back = None
            else:
                back = date.fromisoformat(s["expected_restart"]) + timedelta(days=s["restart_to_ship_days"] or 0)
            if back is None or back > t:
                out[s["site_id"]] = {"incident_id": i.id, "title": i.title, "back": back, "capacity_pct": s["capacity_pct"]}
    return out


class _Projector:
    """Projections for a part/plant, with and without one PO line moved, cached per call."""

    def __init__(self, db: Session, t: date):
        self.db, self.t, self.base = db, t, {}

    def run(self, part_id: int, plant_id: int, horizon: int, overrides: Optional[dict] = None) -> E.Projection:
        key = (part_id, plant_id, horizon)
        if not overrides and key in self.base:
            return self.base[key]
        fr = S.gather_inputs(self.db, part_id, plant_id, self.t, horizon, po_overrides=overrides)
        p = E.project("x", self.t, horizon, fr["opening_usable"] or 0, S._demand(fr), S._receipts(fr["receipts"]))
        if not overrides:
            self.base[key] = p
        return p


def _effect(proj: _Projector, po: POLine, new_dock: date) -> dict:
    horizon = min(MAX_WINDOW_DAYS, max(28, (new_dock - proj.t).days + 8))
    before = proj.run(po.part_id, po.plant_id, horizon)
    after = proj.run(po.part_id, po.plant_id, horizon, {po.id: new_dock})
    plant = po.plant.code
    b, a = before.first_shortage_date, after.first_shortage_date
    extra = round(after.peak_backlog - before.peak_backlog, 1)
    if a and (b is None or a < b):
        text = (f"{plant} would run short on {_day(a)}" + (f" instead of {_day(b)}" if b else " (no shortage otherwise)")
                + f", up to {_n(after.peak_backlog)} {po.part.uom} short")
        kind = "new_shortage" if b is None else "earlier_shortage"
    elif extra > 0:
        text = f"{plant}'s shortage from {_day(b)} gets {_n(extra)} {po.part.uom} deeper"
        kind = "deeper_shortage"
    elif b:
        text = f"{plant}'s shortage from {_day(b)} gets no worse"
        kind = "none"
    else:
        text = f"No shortage at {plant} within {horizon} days: stock covers the delay"
        kind = "none"
    return {"kind": kind, "text": text, "first_shortage_before": _d(b), "first_shortage_if_late": _d(a),
            "extra_units_short": max(extra, 0), "horizon_days": horizon}


def late_po_risk(db: Session, t: Optional[date] = None, with_effect: bool = True) -> dict:
    t = t or S.today()
    tol = _tolerances(db)
    rows = db.scalars(select(ReceiptRecord).where(ReceiptRecord.commit_date.is_not(None))).all()
    stats, g, gd = _stats(rows, tol, t)
    down = _down_sites(db, t)
    proj = _Projector(db, t)
    items = []
    for po in db.scalars(select(POLine).where(POLine.status == "open", POLine.commit_date.is_not(None))):
        site = po.site
        st = stats.get(po.site_id)
        delay = st["delay"] if st else gd
        reasons: list[str] = []
        if st:
            reasons.append(f"{site.code} delivered {st['late']} of {st['n']} lines late in the last 12 months "
                           f"(recent deliveries count more)")
            p = st["rate"]
        else:
            reasons.append(f"No delivery history for {site.code}: using the overall late rate of {g * 100:.0f}%")
            p = g
        status = "open"
        if po.commit_date < t:
            p, status = 1.0, "overdue"
            reasons.insert(0, f"Already {plural((t - po.commit_date).days, 'day')} past its commitment")
            new_dock = t + timedelta(days=delay)
        else:
            o = _odds(min(max(p, 0.01), 0.99))
            pushes = _pushes(db, po)
            if pushes:
                o *= PUSH_ODDS ** min(pushes, 2)
                reasons.append(f"Commitment already pushed out {plural(pushes, 'time')} "
                               f"(original {_d(po.original_commit_date)})")
            if po.in_transit:
                o *= IN_TRANSIT_ODDS
                reasons.append("Already shipped: in transit")
            elif not po.confirmed:
                o *= UNCONFIRMED_ODDS
                reasons.append("Not confirmed by the supplier")
            p = min(max(_prob(o), 0.02), 0.98)
            new_dock = po.commit_date + timedelta(days=delay)
            d = down.get(po.site_id)
            if d and not po.in_transit:
                p = max(p, 0.95)
                if d["back"] is not None:
                    delay = max(delay, (d["back"] - po.commit_date).days)
                    new_dock = po.commit_date + timedelta(days=delay)
                reasons.insert(0, f"{site.code} is down: {d['title']} (usable again "
                                  f"{_day(d['back']) if d['back'] else 'date unknown'})")
        p = round(p, 2)
        item = {"po_line_id": po.id, "ref": f"{po.po_number}/{po.line_number}", "part_id": po.part_id,
                "part_number": po.part.part_number, "plant_id": po.plant_id, "plant_code": po.plant.code,
                "site_code": site.code, "supplier": site.supplier.name, "supplier_id": site.supplier_id,
                "qty": po.qty, "uom": po.uom, "commit_date": _d(po.commit_date), "confirmed": po.confirmed,
                "in_transit": po.in_transit, "buyer": po.buyer, "probability": p, "band": _band(p), "status": status,
                "expected_delay_days": delay, "predicted_dock_date": _d(new_dock), "reasons": reasons,
                "history": {"lines": st["n"], "late": st["late"]} if st else None,
                "link": f"/parts/{po.part_id}?plant={po.plant_id}", "effect": None}
        if with_effect and item["band"] != "low":
            item["effect"] = _effect(proj, po, new_dock)
        items.append(item)
    items.sort(key=lambda x: (-x["probability"], x["commit_date"], x["ref"]))
    return {"as_of": t.isoformat(), "overall_late_rate": round(g, 3), "overall_delay_days": gd, "items": items,
            "counts": {b: sum(1 for x in items if x["band"] == b) for b in ("high", "medium", "low")},
            "backtest": backtest(db, t, rows, tol),
            "method": ("Each supplier site's late rate over the last 12 months (recent deliveries count more, "
                       "smoothed toward the overall rate), adjusted for push-outs, confirmation and shipping status. "
                       "Bands: high 50%+, medium 25-49%, low under 25%.")}


def backtest(db: Session, t: date, rows: Optional[list] = None, tol: Optional[dict] = None) -> dict:
    """How well would the site late rate have predicted the last 180 days of receipts, each
    predicted with what was known 7 days before its commitment?"""
    tol = tol if tol is not None else _tolerances(db)
    rows = rows if rows is not None else db.scalars(select(ReceiptRecord).where(ReceiptRecord.commit_date.is_not(None))).all()
    test = [r for r in rows if t - timedelta(days=BACKTEST_DAYS) <= r.commit_date <= t and r.received_date <= t]
    cache: dict[date, tuple] = {}
    bm = bb = 0.0
    flagged = flagged_late = low = low_late = late_total = 0
    scored = 0
    for r in test:
        asof = r.commit_date - timedelta(days=BACKTEST_LEAD)
        if asof not in cache:
            cache[asof] = _stats(rows, tol, asof)
        st, g, _ = cache[asof]
        if r.site_id not in st:
            continue
        p = st[r.site_id]["rate"]
        y = 1.0 if (r.received_date - r.commit_date).days > tol.get(r.site_id, 0) else 0.0
        scored += 1
        late_total += int(y)
        bm += (p - y) ** 2
        bb += (g - y) ** 2
        if p >= MEDIUM:
            flagged += 1
            flagged_late += int(y)
        else:
            low += 1
            low_late += int(y)
    if not scored:
        return {"lines": 0, "text": "Not enough delivery history to test the predictions yet."}
    skill = 1 - bm / bb if bb else 0.0
    fr = flagged_late / flagged * 100 if flagged else None
    lr = low_late / low * 100 if low else None
    text = (f"Tested on {scored} deliveries of the last {BACKTEST_DAYS} days, each predicted with what was known a week "
            f"before it was due: {late_total} were late. ")
    if fr is not None and lr is not None:
        text += (f"Lines rated medium or high were late {fr:.0f}% of the time, lines rated low {lr:.0f}%. ")
    text += (f"That is {abs(skill) * 100:.0f}% {'better' if skill >= 0 else 'worse'} than giving every line the "
             f"same average chance (Brier score).")
    return {"lines": scored, "late": late_total, "brier": round(bm / scored, 4), "brier_baseline": round(bb / scored, 4),
            "skill": round(skill, 3), "flagged": flagged, "flagged_late_pct": None if fr is None else round(fr, 1),
            "low": low, "low_late_pct": None if lr is None else round(lr, 1), "text": text}


# =========================================================================== shortages and why

def _combos(db: Session) -> set[tuple[int, int]]:
    c = {tuple(r) for r in db.execute(select(DemandLine.part_id, DemandLine.plant_id).distinct())}
    c |= {tuple(r) for r in db.execute(select(ApprovedSource.part_id, ApprovedSource.plant_id).distinct())}
    return c


CAUSE_TYPES = ("po_pushed_out", "po_late", "demand_increase", "po_unconfirmed", "sourcing_missing",
               "qualification_expired", "inventory_missing", "inventory_stale")


def shortages(db: Session, t: date, start: date, end: date, plant_ids: Optional[set] = None,
              part_ids: Optional[set] = None, late: Optional[dict] = None) -> list[dict]:
    horizon = min(MAX_WINDOW_DAYS, max(1, (end - t).days + 1))
    queue.ensure_fresh(db)
    exc = [e for e in queue.list_items(db, "active") if e["type"] in CAUSE_TYPES]
    down = _down_sites(db, t)
    late_items = (late or {}).get("items", [])
    out = []
    for pid, plid in sorted(_combos(db)):
        if (plant_ids and plid not in plant_ids) or (part_ids and pid not in part_ids):
            continue
        fr = S.gather_inputs(db, pid, plid, t, horizon)
        p = E.project("x", t, horizon, fr["opening_usable"] or 0, S._demand(fr), S._receipts(fr["receipts"]))
        win = [r for r in p.rows if start <= r.date <= end and r.backlog > 0]
        if not win:
            continue
        part, plant = db.get(Part, pid), db.get(Plant, plid)
        demand = sum(r.demand for r in p.rows if r.date <= end)
        receipts = sum(r.receipts for r in p.rows if r.date <= end)
        why: list[str] = []
        for f in fr["flags"]:
            if f["name"] == "Usable stock" and f["status"] in ("unknown", "stale"):
                why.append("No stock count on record: counted as zero" if f["status"] == "unknown"
                           else f"Stock count is old ({f['note']})")
        for e in exc:
            if e["part_id"] == pid and e["plant_id"] == plid and e["type"] not in ("inventory_missing", "inventory_stale"):
                why.append(e["title"])
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == pid, ApprovedSource.plant_id == plid)).all()
        for s in srcs:
            if s.site_id in down:
                why.append(f"Supplier site {s.site.code} is down: {down[s.site_id]['title']}")
        for x in late_items:
            if x["part_id"] == pid and x["plant_id"] == plid and x["band"] == "high" and x["status"] != "overdue":
                why.append(f"{x['ref']} is likely to be late ({x['probability'] * 100:.0f}%)")
        if fr["notes"]:
            why += [n for n in fr["notes"] if "held" in n or "hold" in n][:1]
        numbers = (f"Stock {_n(fr['opening_usable'] or 0)}, demand {_n(demand)} and receipts {_n(receipts)} "
                   f"{part.uom} up to {_day(end)}")
        if not why:
            why.append("Demand is more than stock plus the receipts due")
        first = p.first_shortage_date
        data_gap = fr["opening_usable"] is None
        forecast_only = False
        if fr.get("forecast_in_demand") and not data_gap:
            fp = E.project("firm", t, horizon, fr["opening_usable"] or 0,
                           {date.fromisoformat(k): v for k, v in fr["demand_firm"].items()}, S._receipts(fr["receipts"]))
            if not any(start <= r.date <= end and r.backlog > 0 for r in fp.rows):
                forecast_only = True
                why.insert(0, "Short only against forecast: firm customer orders are covered")
        out.append({"part_id": pid, "part_number": part.part_number, "description": part.description,
                    "criticality": part.criticality, "plant_id": plid, "plant_code": plant.code,
                    "first_shortage_date": _d(first), "short_in_window_from": _d(win[0].date),
                    "already_short": bool(first and first < start), "units_short": max(r.backlog for r in win),
                    "uom": part.uom, "why": why, "data_gap": data_gap, "forecast_only": forecast_only, "numbers": numbers, "link": f"/parts/{pid}?plant={plid}"})
    out.sort(key=lambda r: (r["short_in_window_from"], r["criticality"], -r["units_short"]))
    return out


# =========================================================================== incident summary

def _site_line(s: dict, t: date) -> str:
    state = f"running at {s['capacity_pct']:g}%" if s["capacity_pct"] else "down"
    rs = date.fromisoformat(s["expected_restart"]) if s["expected_restart"] else None
    back = (f"restart expected {_day(rs)}" + (f" ({(rs - t).days} days from today)" if rs > t else "")) if rs \
        else "restart date not known yet"
    return f"{s['site_name']} ({s['site_code']}) of {s['supplier']} is {state}; {back}"


def _decision_phrase(d: Decision, db: Session) -> str:
    lbl = (d.details or {}).get("label") or d.option.replace("_", " ")
    return (f"#{d.id} {lbl} for {db.get(Part, d.part_id).part_number} @ {db.get(Plant, d.plant_id).code}, "
            f"{_n(d.allocated_qty)} units, {_money(d.estimated_cost)} ({d.status})")


def incident_summary(db: Session, i: Incident, t: Optional[date] = None) -> dict:
    """A short, plain-language write-up for leadership, built from the incident's records."""
    t = t or S.today()
    sites = [dict(x, supplier=db.get(SupplierSite, x["site_id"]).supplier.name,
                  site_name=db.get(SupplierSite, x["site_id"]).name) for x in S.incident_sites(db, i)]
    impact = S.incident_impact(db, i)
    cust = CH.incident_customer_impact(db, i)
    decs = db.scalars(select(Decision).where(Decision.incident_id == i.id).order_by(Decision.created_at)).all()
    short = sorted([p for p in cust["parts"] if p["first_shortage_date"]], key=lambda p: p["first_shortage_date"])
    sources = [{"label": f"Incident #{i.id}", "link": f"/incidents/{i.id}"}]
    sections = []

    # what happened
    closed = i.status == "closed"
    happened = f"Since {_day(i.start_date)}: " + "; ".join(_site_line(s, t) for s in sites) + "."
    if closed:
        happened = (f"From {_day(i.start_date)}: {sites[0]['site_name']} ({sites[0]['site_code']}) of {sites[0]['supplier']}. "
                    f"Closed{' on ' + _day(i.closed_at.date()) if i.closed_at else ''}"
                    + (f"; it actually restarted {_day(i.actual_restart_date)}" if i.actual_restart_date else "") + ".")
    if (i.notes or "").strip():
        note = i.notes.strip().splitlines()[0][:200]
        happened += f" Latest note: \"{note}\""
    sections.append({"key": "happened", "title": "What happened", "text": happened})

    # impact
    n_aff = len(impact["affected"])
    single = [a for a in impact["affected"] if a["single_sourced"]]
    if not n_aff:
        imp = "No part on record buys from the affected sites, so no plant is exposed."
    else:
        imp = (f"{plural(n_aff, 'part/plant combination')} {verb(n_aff, 'buys', 'buy')} from the site ({', '.join(impact['parts'])} at "
               f"{', '.join(impact['plants'])}), with {plural(impact['open_po_line_count'], 'open PO line')}"
               + (f"; {', '.join(a['part_number'] + ' @ ' + a['plant_code'] for a in single)} "
                  f"{'has' if len(single) == 1 else 'have'} no other approved source" if single else "") + ". ")
        if short:
            lines = [f"{p['part_number']} @ {p['plant_code']} from {_day(date.fromisoformat(p['first_shortage_date']))} "
                     f"(up to {_n(p['peak_backlog'])} short)" for p in short]
            imp += f"If nothing is done, {plural(len(short), 'part/plant combination')} {verb(len(short), 'runs', 'run')} short within {cust['horizon_days']} days: " + "; ".join(lines) + ". "
            if cust["finished_units_short"]:
                who = ", ".join(c["customer"] for c in cust["customers"][:3])
                imp += (f"That puts {_n(cust['finished_units_short'])} finished units at risk for {who}, "
                        f"about {_money(cust['revenue_at_risk'])} of sales.")
        else:
            imp += f"Stock and other supply cover the next {cust['horizon_days']} days: no shortage is expected."
    sections.append({"key": "impact", "title": "Impact", "text": imp.strip()})

    # response
    if decs:
        by = {}
        for d in decs:
            by.setdefault(d.status, []).append(d)
        resp = f"{plural(len(decs), 'decision')} recorded: " + "; ".join(_decision_phrase(d, db) for d in decs[:5]) + "."
        sources.append({"label": "Decisions", "link": f"/decisions?incident={i.id}"})
    else:
        resp = "No response has been decided yet."
    best = None
    if short and not closed:
        p0 = short[0]
        pid = db.scalar(select(Part.id).where(Part.part_number == p0["part_number"]))
        plid = db.scalar(select(Plant.id).where(Plant.code == p0["plant_code"]))
        sug = suggest_responses(db, i, pid, plid, horizon=cust["horizon_days"], t=t)
        best = next((o for o in sug.get("options", []) if o["best"]), None)
        if best and not decs:
            resp += (f" Suggested for {p0['part_number']} @ {p0['plant_code']}: {best['label']}, which "
                     f"{best['coverage_text']} for {_money(best['response_cost'])}.")
    sections.append({"key": "response", "title": "What we are doing", "text": resp})

    # open points
    asks = []
    waiting = [d for d in decs if d.status == "proposed"]
    if waiting:
        asks.append(f"{plural(len(waiting), 'decision')} waiting for approval ({', '.join('#' + str(d.id) for d in waiting)})")
    overdue = [d for d in decs if d.status in ("proposed", "approved") and d.due_date < t]
    if overdue:
        asks.append(f"{plural(len(overdue), 'decision')} past their due date")
    if not closed and any(s["expected_restart"] is None for s in sites):
        asks.append("the supplier's restart date: until it is known, all its shipments are counted as blocked")
    if cust.get("flags"):
        asks.append("missing data: " + "; ".join(cust["flags"][:2]))
    if not closed and short and not decs:
        asks.append("a response for the parts that run short")
    sections.append({"key": "needed", "title": "Open points",
                     "text": ("Needed: " + "; ".join(asks) + ".") if asks else "Nothing is waiting on anyone."})

    if closed:
        head = f"{i.title}: closed"
    elif short:
        head = (f"{i.title}: {plural(len(short), 'part')} {verb(len(short), 'runs', 'run')} short from {_day(date.fromisoformat(short[0]['first_shortage_date']))}"
                + (f", {_money(cust['revenue_at_risk'])} of sales at risk" if cust["revenue_at_risk"] else ""))
    else:
        head = f"{i.title}: no shortage expected in the next {cust['horizon_days']} days"
    text = head + "\n\n" + "\n\n".join(f"{s['title']}: {s['text']}" for s in sections)
    return {"incident_id": i.id, "headline": head, "sections": sections, "text": text, "sources": sources,
            "generated_at": t.isoformat(), "facts": {"parts_short": len(short), "revenue_at_risk": cust["revenue_at_risk"],
                                                    "finished_units_short": cust["finished_units_short"],
                                                    "decisions": len(decs), "waiting": len(waiting)},
            "basis": ("Written by the app from this incident's records, its do-nothing projection and its decisions. "
                      "Nobody has reviewed it: check it before you send it on.")}


# =========================================================================== suggested response

def _candidates(db: Session, i: Incident, part: Part, plant: Plant, t: date) -> tuple[list[dict], list[str]]:
    hit = {x["site_id"] for x in S.incident_sites(db, i)}
    cands, notes = [], []
    for s in db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == part.id, ApprovedSource.plant_id == plant.id)
                        .order_by(ApprovedSource.id)):
        if s.site_id in hit:
            continue
        if s.approval_status == "disqualified":
            notes.append(f"{s.site.code} left out: disqualified")
            continue
        if s.site.supplier.compliance_status == "blocked":
            notes.append(f"{s.site.code} left out: {s.site.supplier.name} is blocked by compliance screening")
            continue
        cands.append({"type": "alternate", "source_id": s.id})
    for other in db.scalars(select(Plant).where(Plant.id != plant.id).order_by(Plant.code)):
        inv = S.latest_inventory(db, part.id, other.id)
        if inv and inv.usable_qty > 0:
            cands.append({"type": "transfer", "from_plant_id": other.id, "transfer_days": 2})
    for po in db.scalars(select(POLine).where(POLine.part_id == part.id, POLine.plant_id == plant.id,
                                              POLine.status == "open").order_by(POLine.commit_date)):
        if po.site_id in hit or not po.commit_date or po.commit_date <= t + timedelta(days=2):
            continue
        cost = round(EXPEDITE_COST_SHARE * (part.unit_cost or 0) * po.qty, 2)
        cands.append({"type": "expedite", "po_line_id": po.id, "new_dock_date": (t + timedelta(days=2)).isoformat(),
                      "cost": cost, "_assumed_cost": True})
    for lot in db.scalars(select(InventoryLot).where(InventoryLot.part_id == part.id, InventoryLot.plant_id == plant.id,
                                                     InventoryLot.status.in_(("hold", "quarantine")))):
        if lot.expected_release_date:
            cands.append({"type": "lot_release", "lot_id": lot.id, "reason": "if the re-check passes"})
        else:
            notes.append(f"Lot {lot.lot_number} left out: no expected release date")
    return cands, notes


def _moves_shortage(x: dict) -> Optional[str]:
    """A transfer that makes the sending plant run short (or short sooner) only moves the problem."""
    if x.get("type") != "transfer":
        return None
    b, a = x.get("donor_first_shortage_before"), x.get("donor_first_shortage_after")
    if a and (b is None or a < b):
        return f"{x['from_plant_code']} would then run short on {_day(date.fromisoformat(a))}" + \
            (f" instead of {_day(date.fromisoformat(b))}" if b else "")
    return None


def suggest_responses(db: Session, i: Incident, part_id: int, plant_id: int, horizon: int = 28,
                      t: Optional[date] = None) -> dict:
    """Try every response the records allow, alone and together, and rank them by how much of
    the shortage they cover and what they cost."""
    t = t or S.today()
    part, plant = db.get(Part, part_id), db.get(Plant, plant_id)
    base = {"horizon_days": horizon, "start_date": t.isoformat(), "responses": []}
    out0 = S.compute_outage_scenario(S.freeze_outage_scenario(db, i, part_id, plant_id, base))
    o = out0["outage"]
    head = {"part_id": part_id, "plant_id": plant_id, "part_number": part.part_number, "plant_code": plant.code,
            "horizon_days": horizon, "uom": part.uom, "do_nothing": {"first_shortage_date": o["first_shortage_date"],
                                                                     "peak_backlog": o["peak_backlog"],
                                                                     "ending_backlog": o["ending_backlog"],
                                                                     "shortage_cost": o["shortage_cost"]},
            "rate_per_unit_day": out0["costs"]["rate_per_unit_day"]}
    if not o["peak_backlog"]:
        return {**head, "options": [], "left_out": [],
                "text": f"No shortage expected for {part.part_number} @ {plant.code} in {horizon} days: nothing to do."}
    gap = o["peak_backlog"]
    cands, left_out = _candidates(db, i, part, plant, t)
    valid = []
    for c in cands:
        r = {k: v for k, v in c.items() if not k.startswith("_")}
        if r["type"] in ("alternate", "transfer"):
            r["qty"] = gap
        try:
            S._freeze_response(db, r, part, plant, t, horizon)
        except (ValueError, KeyError, TypeError) as e:
            left_out.append(f"{r['type']}: {e}")
            continue
        valid.append((r, c.get("_assumed_cost", False)))
    if not valid:
        return {**head, "options": [], "left_out": left_out,
                "text": (f"{part.part_number} @ {plant.code} runs short from {_day(date.fromisoformat(o['first_shortage_date']))} but the records "
                         "hold no alternate source, stock elsewhere, PO to expedite or lot to release.")}
    valid = valid[:8]
    req = {**base, "responses": [r for r, _ in valid]}
    res = S.compute_outage_scenario(S.freeze_outage_scenario(db, i, part_id, plant_id, req))
    rate = res["costs"]["rate_per_unit_day"]
    peak0 = res["outage"]["peak_backlog"] or gap
    opts = []  # (result, request to save it as a scenario, cost assumed, shortage it moves elsewhere)
    keep = []  # responses that hurt nobody else: these make up the combined plan
    for k, x in enumerate(res["responses"]):
        if "error" in x:
            left_out.append(f"{x.get('label') or valid[k][0]['type']}: {x['error']}")
            continue
        harm = _moves_shortage(x)
        opts.append((x, {**base, "responses": [valid[k][0]]}, valid[k][1], harm))
        if not harm:
            keep.append(valid[k])
    if len(keep) > 1:
        preq = {**base, "responses": [r for r, _ in keep]}
        plan = S.compute_outage_scenario(S.freeze_outage_scenario(db, i, part_id, plant_id, preq)).get("plan")
        if plan:
            opts.append((plan, preq, any(a for _, a in keep), None))
    rows = []
    for x, request, assumed, harm in opts:
        covered = max(peak0 - x["peak_backlog"], 0)
        pct = round(covered / peak0 * 100) if peak0 else 0
        parts = x.get("parts") or [x]  # the combined plan: its steps' warnings
        risks = []
        for y in parts:
            risks += list(y.get("limited_by", []))
            risks += [f if isinstance(f, str) else f"{f.get('name')}: {f.get('note')}" for f in y.get("flags", [])]
        risks = list(dict.fromkeys(risks))
        if assumed:
            risks.append(f"Expedite cost assumed at {EXPEDITE_COST_SHARE * 100:.0f}% of the line's value: ask the supplier")
        if x.get("arrives_after_horizon"):
            risks.append("Arrives after the planning horizon")
        if x["peak_backlog"] <= 0:
            ctext = f"covers the whole shortage ({_n(peak0)} {part.uom})"
        elif covered <= 0:
            ctext = "does not reduce the shortage"
        else:
            ctext = f"covers {pct}% of the shortage ({_n(covered)} of {_n(peak0)} {part.uom})"
        rows.append({"key": x["key"], "label": x["label"] if x["key"] != "plan" else "Combined plan: "
                     + ", ".join(p["label"] for p in x["parts"] if "error" not in p),
                     "type": x.get("type", "plan"), "coverage_pct": pct, "remaining_peak": x["peak_backlog"],
                     "first_shortage_date": x["first_shortage_date"], "response_cost": x["response_cost"],
                     "total_cost": x["total_cost"], "arrival_date": x.get("arrival_date"), "coverage_text": ctext,
                     "risks": risks, "request": request, "best": False, "moves_shortage": harm,
                     "cost_per_unit": round(x["response_cost"] / covered, 2) if covered else None})
    if rate is not None:
        rows.sort(key=lambda r: (bool(r["moves_shortage"]), r["total_cost"], r["remaining_peak"], r["response_cost"]))
        basis = f"lowest total cost: response cost plus ${rate:g} per unit per day short"
    else:
        rows.sort(key=lambda r: (bool(r["moves_shortage"]), r["remaining_peak"], r["response_cost"], len(r["risks"])))
        basis = "most shortage covered, then lowest cost (the cost of being short is unknown)"
    useful = [r for r in rows if r["coverage_pct"] > 0 and not r["moves_shortage"]]
    text = (f"Doing nothing, {part.part_number} @ {plant.code} runs short from {_day(date.fromisoformat(o['first_shortage_date']))}, "
            f"up to {_n(peak0)} {part.uom}.")
    if useful:
        b = useful[0]
        b["best"] = True
        text += f" Best: {b['label']}, which {b['coverage_text']} for {_money(b['response_cost'])}"
        if b["total_cost"] is not None:
            text += f" ({_money(b['total_cost'])} all-in with the remaining shortage)"
        text += "."
        alt = next((r for r in useful if r is not b), None)
        if alt:
            text += f" Next: {alt['label']}, {alt['coverage_text']} for {_money(alt['response_cost'])}."
        if b["risks"]:
            text += f" Check first: {b['risks'][0]}."
    else:
        text += " None of the responses on record reduces it in time without moving the shortage to another plant."
    moved = [r for r in rows if r["moves_shortage"]]
    if moved:
        text += f" Left out of the plan: {moved[0]['label']}, because {_lc(moved[0]['moves_shortage'])}."
    return {**head, "options": rows, "left_out": left_out, "basis": basis, "text": text,
            "confidence": res["confidence"]["level"]}


# =========================================================================== ask in plain English

WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "a": 1, "a couple of": 2, "couple of": 2}
PART_STOP = {"assembly", "mounting", "control", "module", "with", "part", "head", "pressure", "coolant"}
EXAMPLES = ["Which plants run short next week and why?", "Which POs are likely to be late?",
            "What is waiting for my approval?", "How is Sensorix doing?", "What happens with GSK-100?",
            "Which incidents are open?", "What should I work on today?"]


def _window(q: str, t: date, default_days: int) -> tuple[date, date, str, bool]:
    wd = t.weekday()
    if "today" in q:
        return t, t, "Today", True
    if "tomorrow" in q:
        return t + timedelta(days=1), t + timedelta(days=1), "Tomorrow", True
    if "next week" in q:
        s = t + timedelta(days=7 - wd)
        return s, s + timedelta(days=6), f"Next week ({_day(s)} to {_day(s + timedelta(days=6))})", True
    if "this week" in q:
        e = t + timedelta(days=6 - wd)
        return t, e, f"This week (to {_day(e)})", True
    if "next month" in q or "this month" in q:
        return t, t + timedelta(days=29), "Next 30 days", True
    if "fortnight" in q:
        return t, t + timedelta(days=13), "Next 14 days", True
    num = r"(\d+|" + "|".join(sorted(WORDNUM, key=len, reverse=True)) + ")"
    m = re.search(rf"(?:next|in|within|coming|over)\s+(?:the\s+)?(?:next\s+)?{num}\s+(day|week|month)s?", q)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else WORDNUM[m.group(1)]
        days = min(n * {"day": 1, "week": 7, "month": 30}[m.group(2)], MAX_WINDOW_DAYS)
        return t, t + timedelta(days=days - 1), f"Next {days} days", True
    m = re.search(r"(?:by|before|until)\s+(\d{4}-\d{2}-\d{2})", q)
    if m:
        e = min(date.fromisoformat(m.group(1)), t + timedelta(days=MAX_WINDOW_DAYS - 1))
        return t, max(e, t), f"Up to {_day(e)}", True
    return t, t + timedelta(days=default_days - 1), f"Next {default_days} days", False


def _entities(db: Session, q: str) -> dict:
    found = {"plants": [], "parts": [], "suppliers": []}
    for p in db.scalars(select(Plant).order_by(Plant.code)):
        names = [p.code.lower()] + [w for w in re.findall(r"[a-z]+", p.name.lower()) if len(w) >= 4 and w != "assembly"]
        if any(re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", q) for n in names):
            found["plants"].append(p)
    for p in db.scalars(select(Part).order_by(Part.part_number)):
        words = [w for w in re.findall(r"[a-z]+", p.description.lower()) if len(w) >= 4 and w not in PART_STOP]
        if p.part_number.lower() in q or any(re.search(rf"\b{re.escape(w)}s?\b", q) for w in words):
            found["parts"].append(p)
    for s in db.scalars(select(Supplier).order_by(Supplier.name)):
        first = re.findall(r"[a-z]+", s.name.lower())
        keys = {s.code.lower(), s.name.lower()} | ({first[0]} if first and len(first[0]) >= 4 else set())
        keys |= {x.code.lower() for x in s.sites}
        if any(re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", q) for k in keys):
            found["suppliers"].append(s)
    return found


def _intent(q: str, ent: dict) -> str:
    if re.search(r"\b(help|what can you|what do you|examples?)\b", q):
        return "help"
    if re.search(r"\blate\b|\bdelay|\bslip|on time|on-time", q) and re.search(r"\bpo|order|deliver|shipment|arriv", q):
        return "late_pos"
    if re.search(r"short|run(s|ning)? out|stock ?out|shortage|enough stock|cover", q):
        return "shortages"
    if re.search(r"approv|sign.?off|decision|waiting for me", q):
        return "decisions"
    if re.search(r"incident|outage|disruption|fire|flood|strike", q):
        return "incidents"
    if re.search(r"\b(my|i)\b.*\b(today|plate|work on|to do|todo|focus|exceptions?|actions?)\b", q):
        return "my_work"
    if ent["suppliers"]:
        return "supplier"
    if ent["parts"]:
        return "part"
    if re.search(r"\blate\b", q):
        return "late_pos"
    return "unknown"


def ask(db: Session, user: User, question: str, t: Optional[date] = None) -> dict:
    t = t or S.today()
    q = " ".join(question.lower().replace("?", " ").split())
    ent = _entities(db, q)
    intent = _intent(q, ent)
    understood = [f"Plant {p.code}" for p in ent["plants"]] + [f"Part {p.part_number}" for p in ent["parts"]] + \
                 [f"Supplier {s.name}" for s in ent["suppliers"]]
    plant_ids = {p.id for p in ent["plants"]} or None
    part_ids = {p.id for p in ent["parts"]} or None
    sup_ids = {s.id for s in ent["suppliers"]} or None
    res: dict = {"question": question, "intent": intent, "understood": understood, "columns": [], "rows": [],
                 "links": [], "suggestions": [], "note": ""}

    if intent == "shortages":
        start, end, label, _ = _window(q, t, 14)
        res["understood"].insert(0, label)
        late = late_po_risk(db, t, with_effect=False)
        rows = shortages(db, t, start, end, plant_ids, part_ids, late)
        if sup_ids:
            src_pairs = {(s.part_id, s.plant_id) for s in db.scalars(select(ApprovedSource).join(SupplierSite).where(
                SupplierSite.supplier_id.in_(sup_ids)))}
            rows = [r for r in rows if (r["part_id"], r["plant_id"]) in src_pairs]
        if not rows:
            res["answer"] = f"No part runs short {label.lower()}" + (" for what you asked about" if understood else "") + \
                            ". Stock and the receipts due cover demand."
        else:
            plants = sorted({r["plant_code"] for r in rows})
            res["answer"] = (f"{plural(len(rows), 'part/plant combination')} {verb(len(rows), 'runs', 'run')} short {label[0].lower() + label[1:]}, at "
                             f"{plural(len(plants), 'plant')}: {', '.join(plants)}. ") + " ".join(
                f"{r['part_number']} @ {r['plant_code']}: " + ("may be short (no stock count on record, so stock "
                                                               "is counted as zero) " if r["data_gap"] else "short ")
                + (f"already (since {_day(date.fromisoformat(r['first_shortage_date']))})" if r["already_short"]
                   else f"from {_day(date.fromisoformat(r['short_in_window_from']))}")
                + f", up to {_n(r['units_short'])} {r['uom']}."
                + ("" if r["data_gap"] else f" Why: {_lc(r['why'][0])}.") for r in rows[:4])
        res["columns"] = [{"key": "plant_code", "label": "Plant"}, {"key": "part_number", "label": "Part"},
                          {"key": "short_from", "label": "Short from", "type": "date"},
                          {"key": "units_short", "label": "Units short", "type": "number"},
                          {"key": "why_text", "label": "Why"}]
        res["rows"] = [{**r, "short_from": r["first_shortage_date"] if r["already_short"] else r["short_in_window_from"],
                        "why_text": " · ".join(r["why"]) + f" ({r['numbers']})"} for r in rows]
        res["note"] = ("From each part's projection (stock, dated demand and open POs), the same one the Parts page "
                       "uses. Reasons come from the open exceptions, incidents and the late-PO prediction.")
        res["links"] = [{"label": "Daily Exceptions", "to": "/exceptions?type=projected_shortage"}]
        res["suggestions"] = ["Which POs are likely to be late?", "Which plants run short in the next 30 days?"]

    elif intent == "late_pos":
        late = late_po_risk(db, t)
        items = [x for x in late["items"] if x["band"] != "low"]
        if plant_ids:
            items = [x for x in items if x["plant_id"] in plant_ids]
        if part_ids:
            items = [x for x in items if x["part_id"] in part_ids]
        if sup_ids:
            items = [x for x in items if x["supplier_id"] in sup_ids]
        if not items:
            res["answer"] = "No open PO line looks likely to be late" + (" for what you asked about." if understood else ".")
        else:
            res["answer"] = f"{plural(len(items), 'open PO line')} {verb(len(items), 'is', 'are')} likely to be late. " + " ".join(
                f"{x['ref']} ({x['part_number']} @ {x['plant_code']} from {x['site_code']}, due "
                f"{_day(date.fromisoformat(x['commit_date']))}): {x['probability'] * 100:.0f}% - {_lc(x['reasons'][0])}."
                + (f" If it is late, {_lc(x['effect']['text'])}." if x.get("effect") and x["status"] != "overdue" else "") for x in items[:3])
        res["columns"] = [{"key": "ref", "label": "PO line"}, {"key": "part_number", "label": "Part"},
                          {"key": "plant_code", "label": "Plant"}, {"key": "site_code", "label": "Site"},
                          {"key": "commit_date", "label": "Due", "type": "date"},
                          {"key": "probability", "label": "Chance late", "type": "pct"},
                          {"key": "effect_text", "label": "If late"}]
        res["rows"] = [{**x, "effect_text": (x["effect"] or {}).get("text", "")} for x in items]
        res["note"] = late["backtest"]["text"]
        res["links"] = [{"label": "All predictions", "to": "/assistant?tab=late"}]
        res["suggestions"] = ["Which plants run short next week and why?"]

    elif intent == "decisions":
        decs = queue.awaiting_decisions(db, user)
        if user.role != "approver":
            decs = decs + [d for d in db.scalars(select(Decision).where(Decision.status == "proposed",
                                                                       Decision.proposed_by == user.username))]
        res["answer"] = (f"{plural(len(decs), 'decision')} waiting" if decs else "Nothing is waiting for you") + \
            ("" if not decs else ": " + "; ".join(_decision_phrase(d, db) + (" - overdue" if d.due_date < t and
                                                                               d.status in ("proposed", "approved") else "")
                                                for d in decs[:5])) + "."
        res["columns"] = [{"key": "id", "label": "#"}, {"key": "what", "label": "Decision"},
                          {"key": "status", "label": "Status"}, {"key": "due_date", "label": "Due", "type": "date"}]
        res["rows"] = [{"id": d.id, "what": _decision_phrase(d, db), "status": d.status, "due_date": _d(d.due_date),
                        "link": f"/approvals?decision={d.id}"} for d in decs]
        res["links"] = [{"label": "Approvals", "to": "/approvals"}]

    elif intent == "incidents":
        incs = db.scalars(select(Incident).where(Incident.status != "closed").order_by(Incident.start_date.desc())).all()
        if sup_ids:
            incs = [i for i in incs if any(db.get(SupplierSite, s["site_id"]).supplier_id in sup_ids
                                           for s in S.incident_sites(db, i))]
        heads = [(i, incident_summary(db, i, t)) for i in incs[:5]]
        res["answer"] = (f"{plural(len(incs), 'open incident')}. " + " ".join(h["headline"] + "." for _, h in heads)) if incs \
            else "No incident is open."
        res["columns"] = [{"key": "id", "label": "#"}, {"key": "headline", "label": "Summary"},
                          {"key": "start_date", "label": "Since", "type": "date"}]
        res["rows"] = [{"id": i.id, "headline": h["headline"], "start_date": _d(i.start_date),
                        "link": f"/incidents/{i.id}"} for i, h in heads]
        res["links"] = [{"label": "Incidents", "to": "/incidents"}]

    elif intent == "my_work":
        queue.ensure_fresh(db)
        mine = [e for e in queue.list_items(db, "active") if e["owner"] == user.username]
        acts = db.scalars(select(Action).where(Action.status == "open", Action.owner == user.username)).all()
        decs = queue.awaiting_decisions(db, user)
        high = [e for e in mine if e["severity"] == "high"]
        res["answer"] = (f"You have {plural(len(mine), 'open exception')} ({len(high)} high), {plural(len(acts), 'open action')} and "
                         f"{plural(len(decs), 'decision')} waiting for you."
                         + (f" Start with: {high[0]['title']} ({high[0]['part_number']} @ {high[0]['plant_code']})." if high else ""))
        res["columns"] = [{"key": "severity", "label": "Severity"}, {"key": "title", "label": "Exception"},
                          {"key": "where", "label": "Part @ plant"}]
        res["rows"] = [{"severity": e["severity"], "title": e["title"], "where": f"{e['part_number']} @ {e['plant_code']}",
                        "link": f"/exceptions?item={e['item_id']}"} for e in mine]
        res["links"] = [{"label": "My day", "to": "/"}, {"label": "Daily Exceptions", "to": "/exceptions?owner=" + user.username}]

    elif intent == "supplier":
        late = late_po_risk(db, t, with_effect=False)
        rows = []
        down = _down_sites(db, t)
        for s in ent["suppliers"]:
            m = S.site_metrics(db, [x.id for x in s.sites], early_days=s.otd_early_days, late_days=s.otd_late_days)["current"]
            open_pos = [x for x in late["items"] if x["supplier_id"] == s.id]
            risky = [x for x in open_pos if x["band"] != "low"]
            hit = [d for sid, d in down.items() if db.get(SupplierSite, sid).supplier_id == s.id]
            rows.append({"supplier": s.name, "status": s.status,
                         "otd": m["otd_pct"], "dpm": m["dpm"], "open_pos": len(open_pos), "likely_late": len(risky),
                         "incidents": ", ".join(d["title"] for d in hit) or "none", "link": f"/suppliers/{s.id}"})
        res["answer"] = " ".join(
            f"{r['supplier']} ({r['status']}): on time {r['otd'] if r['otd'] is not None else 'unknown'}% over 90 days, "
            f"{r['dpm'] if r['dpm'] is not None else 'unknown'} defects per million, {plural(r['open_pos'], 'open PO line')}, "
            f"{r['likely_late']} likely late; open incidents: {r['incidents']}." for r in rows)
        res["columns"] = [{"key": "supplier", "label": "Supplier"}, {"key": "otd", "label": "On time %", "type": "number"},
                          {"key": "dpm", "label": "DPM", "type": "number"}, {"key": "open_pos", "label": "Open POs", "type": "number"},
                          {"key": "likely_late", "label": "Likely late", "type": "number"},
                          {"key": "incidents", "label": "Open incidents"}]
        res["rows"] = rows
        res["links"] = [{"label": r["supplier"], "to": r["link"]} for r in rows]
        res["suggestions"] = [f"Which POs from {ent['suppliers'][0].name.split()[0]} are likely to be late?"]

    elif intent == "part":
        rows = []
        for p in ent["parts"]:
            for pid, plid in sorted(c for c in _combos(db) if c[0] == p.id):
                if plant_ids and plid not in plant_ids:
                    continue
                fr = S.gather_inputs(db, pid, plid, t, 28)
                pr = E.project("x", t, 28, fr["opening_usable"] or 0, S._demand(fr), S._receipts(fr["receipts"]))
                plant = db.get(Plant, plid)
                rows.append({"part_number": p.part_number, "plant_code": plant.code, "stock": fr["opening_usable"],
                             "first_shortage_date": _d(pr.first_shortage_date), "peak": pr.peak_backlog,
                             "open_pos": len(fr["receipts"]), "link": f"/parts/{pid}?plant={plid}"})
        res["answer"] = " ".join(
            f"{r['part_number']} @ {r['plant_code']}: stock {_n(r['stock']) if r['stock'] is not None else 'unknown'}, "
            + (f"runs short from {_day(date.fromisoformat(r['first_shortage_date']))} (up to {_n(r['peak'])})"
               if r["first_shortage_date"] else "covered for the next 28 days")
            + f", {plural(r['open_pos'], 'open PO line')}." for r in rows) or "That part has no demand or source at any plant."
        res["columns"] = [{"key": "part_number", "label": "Part"}, {"key": "plant_code", "label": "Plant"},
                          {"key": "stock", "label": "Usable stock", "type": "number"},
                          {"key": "first_shortage_date", "label": "First shortage", "type": "date"},
                          {"key": "peak", "label": "Units short", "type": "number"}]
        res["rows"] = rows
        res["links"] = [{"label": f"{r['part_number']} @ {r['plant_code']}", "to": r["link"]} for r in rows]
        res["suggestions"] = [f"Why does {ent['parts'][0].part_number} run short?"]

    else:
        res["answer"] = ("I can answer questions about shortages, late POs, incidents, decisions, suppliers and parts. "
                         "Try one of these." if intent == "help" else
                         "I didn't understand that question. I answer questions about shortages, late POs, incidents, "
                         "decisions waiting for you, suppliers and parts. Try one of these:")
        res["suggestions"] = EXAMPLES
        res["intent"] = "help" if intent == "help" else "unknown"
    if not res["note"]:
        res["note"] = "Worked out by the app from its own records with fixed rules; no outside service is used."
    return res
