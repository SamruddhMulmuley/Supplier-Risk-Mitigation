"""Reports and dashboards for leadership (Batch 11).

* figures(): the headline numbers today: revenue at risk from projected shortages (next 28 days),
  parts short, revenue riding on single points of failure, extra material cost from commodity
  moves, high-risk suppliers, open incidents, overdue actions.
* record_snapshot(): stores the day's figures and top risks. Every queue refresh calls it, so the
  dashboard has a trend and a past month's report can be rebuilt from what was known then.
* decision_outcomes(): for each approved decision, did the plan prevent the shortage?
* monthly_report() / report_pdf() / report_xlsx(): the monthly leadership report.

Rules (see README):
- Revenue at risk = finished units the projected shortages leave unbuilt x product price, over the
  28-day horizon of the exceptions queue. A product short of two parts counts once (the larger).
  Products without a price add nothing and are flagged.
- Margin at risk = revenue at risk x the product's gross margin %. Products without a margin add
  nothing and are flagged.
- A shortage that rests on a data gap (no stock count on record, so stock was counted as zero) is not
  in the headline figures: it may not be real. It is listed under "Data gaps to fix" with what it
  would put at risk if it were.
- A risk's supplier is the primary approved source of the part at that plant.
- "Change" compares with the latest snapshot at least 30 days old (for a report, the previous
  month's last snapshot).
- Decision outcome: "worked" when no stock-out was recorded at the plant from approval to the end
  of the plan's window; "fell short" when stock ran out (an inventory snapshot with no usable stock)
  or, for an incident with a known restart date, when the replay still leaves a shortage; "too early"
  while the window is still running; "no data" when no stock was recorded in the window.
"""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import chain as CH, services as S
from .models import (Action, ApprovedSource, Decision, ExceptionItem, ExecSnapshot, Incident, InventorySnapshot,
                     Part, Plant, Scenario, Supplier, SupplierSite, utcnow)
from .text import day, plural

HORIZON_DAYS = 28
CHANGE_DAYS = 30
TOP_N = 10
NO_SCENARIO_WINDOW_DAYS = 14  # a decision without a scenario is judged up to its due date + this
OPEN_PLAN = ("proposed", "approved", "completed")

# what each figure means, its unit, and which direction is good (for the dashboard and the report)
FIGURES = {
    "revenue_at_risk": ("Revenue at risk, 28 days", "money", "down"),
    "margin_at_risk": ("Margin at risk, 28 days", "money", "down"),
    "data_gaps": ("Shortages resting on missing data", "count", "down"),
    "parts_short": ("Parts projected short", "count", "down"),
    "parts_short_critical": ("Critical (A) parts projected short", "count", "down"),
    "single_source_revenue_per_day": ("Revenue per day on single-source parts", "money", "down"),
    "commodity_cost_per_day": ("Extra cost per day from commodity prices", "money", "down"),
    "suppliers_high_risk": ("High-risk suppliers", "count", "down"),
    "incidents_open": ("Open incidents", "count", "down"),
    "actions_overdue": ("Overdue supplier actions", "count", "down"),
    "exceptions_high": ("High-severity exceptions open", "count", "down"),
    "decisions_awaiting": ("Decisions awaiting approval", "count", None),
    "response_spend_30d": ("Response spend approved, 30 days", "money", None),
}


def _r(x: Optional[float], n: int = 2) -> Optional[float]:
    return None if x is None else round(x, n)


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


# =========================================================================== today's figures

def _primary_suppliers(db: Session) -> dict[tuple[int, int], list[str]]:
    out: dict[tuple[int, int], list[tuple[int, str]]] = defaultdict(list)
    rows = db.execute(select(ApprovedSource.part_id, ApprovedSource.plant_id, ApprovedSource.role, Supplier.name)
                      .join(SupplierSite, SupplierSite.id == ApprovedSource.site_id)
                      .join(Supplier, Supplier.id == SupplierSite.supplier_id)
                      .where(ApprovedSource.approval_status != "disqualified")).all()
    for pid, plid, role, name in rows:
        out[(pid, plid)].append((0 if role == "primary" else 1, name))
    res = {}
    for k, xs in out.items():
        best = min(r for r, _ in xs)
        res[k] = sorted({n for r, n in xs if r == best})
    return res


def _open_plans(db: Session) -> dict[tuple[int, int], Decision]:
    out = {}
    for d in db.scalars(select(Decision).where(Decision.status.in_(OPEN_PLAN)).order_by(Decision.id)):
        out[(d.part_id, d.plant_id)] = d
    return out


def _decision_label(d: Decision) -> str:
    return (d.details or {}).get("label") or d.option.replace("_", " ")


def shortages(db: Session, t: date) -> tuple[list[dict], dict]:
    """Projected shortages in the queue (not cleared), each with its downstream impact, and the
    impact of all of them together."""
    items = db.scalars(select(ExceptionItem).where(ExceptionItem.type == "projected_shortage",
                                                   ExceptionItem.status != "cleared")).all()
    parts = {p.id: p for p in db.scalars(select(Part))}
    plants = {p.id: p for p in db.scalars(select(Plant))}
    sups, plans = _primary_suppliers(db), _open_plans(db)
    rows, results = [], []
    gap_results = []
    for it in items:
        units = float((it.payload or {}).get("impact_units") or 0)
        sd = it.shortage_date or it.key_date
        ds = CH.downstream(db, it.part_id, it.plant_id, units, sd)
        gap = (it.payload or {}).get("data_gap")
        (gap_results if gap else results).append(ds)
        part, plant = parts[it.part_id], plants[it.plant_id]
        unknown = any(p["price_per_unit"] is None for p in ds["products"]) or not ds["products"]
        plan = plans.get((it.part_id, it.plant_id))
        rows.append({"key": f"{it.part_id}-{it.plant_id}", "part_id": it.part_id, "part_number": part.part_number,
                     "description": part.description, "criticality": part.criticality, "uom": part.uom,
                     "plant_id": it.plant_id, "plant_code": plant.code, "shortage_date": _iso(sd),
                     "days_away": (sd - t).days if sd else None, "units_short": _r(units, 1),
                     "revenue_at_risk": ds["revenue_at_risk"], "revenue_unknown": unknown,
                     "margin_at_risk": ds.get("margin_at_risk"), "data_gap": gap,
                     "forecast_only": bool((it.payload or {}).get("forecast_only")),
                     "customers": [c["customer"] for c in ds["customers"]],
                     "suppliers": sups.get((it.part_id, it.plant_id), []), "owner": it.owner,
                     "queue_status": it.status, "exception_id": it.id,
                     "plan": None if plan is None else {"decision_id": plan.id, "status": plan.status,
                                                        "label": _decision_label(plan)},
                     "link": f"/parts/{it.part_id}?plant={it.plant_id}"})
    rows.sort(key=lambda r: (bool(r["data_gap"]), -(r["revenue_at_risk"] or 0), r["shortage_date"] or "9999",
                             r["part_number"]))
    empty = {"customers": [], "revenue_at_risk": 0.0, "margin_at_risk": 0.0, "margin_unknown": False, "flags": [],
             "finished_units_short": 0.0, "products": []}
    together = CH.combine(results) if results else empty
    together["unconfirmed"] = CH.combine(gap_results) if gap_results else empty
    return rows, together


def figures(db: Session, t: date) -> dict:
    risks, together = shortages(db, t)
    confirmed = [r for r in risks if not r["data_gap"]]
    from .evaluation import latest_assessments
    from .signals import part_commodity_exposure
    sp = CH.single_points(db, t)
    commodity = part_commodity_exposure(db, t)
    high = [a for a in latest_assessments(db).values() if a.assessed_risk in ("high", "critical")]
    since = datetime.combine(t - timedelta(days=30), datetime.min.time())
    spend = db.scalar(select(func.sum(Decision.estimated_cost)).where(
        Decision.approved_at.is_not(None), Decision.approved_at >= since,
        Decision.status.in_(("approved", "completed", "verified")))) or 0.0
    f = {"revenue_at_risk": _r(together["revenue_at_risk"] or 0.0),
         "revenue_unknown": any(r["revenue_unknown"] for r in confirmed),
         "margin_at_risk": _r(together.get("margin_at_risk") or 0.0),
         "margin_unknown": bool(together.get("margin_unknown")),
         "finished_units_short": together["finished_units_short"] or 0.0,
         "parts_short": len(confirmed),
         "parts_short_critical": sum(1 for r in confirmed if r["criticality"] == "A"),
         "parts_short_forecast_only": sum(1 for r in confirmed if r["forecast_only"]),
         "data_gaps": len(risks) - len(confirmed),
         "revenue_unconfirmed": _r(together["unconfirmed"]["revenue_at_risk"] or 0.0),
         "single_source_revenue_per_day": sp["revenue_per_day_exposed"] or 0.0,
         "single_points": sum(1 for x in sp["items"] if x["severity"] == "high"),
         "commodity_cost_per_day": _r(sum(max(p["cost_change_per_day"] or 0, 0) for p in commodity)),
         "suppliers_high_risk": len(high),
         "incidents_open": db.scalar(select(func.count()).select_from(Incident).where(Incident.status != "closed")) or 0,
         "actions_overdue": db.scalar(select(func.count()).select_from(Action).where(
             Action.status == "open", Action.due_date.is_not(None), Action.due_date < t)) or 0,
         "exceptions_high": db.scalar(select(func.count()).select_from(ExceptionItem).where(
             ExceptionItem.status.in_(("open", "acknowledged")), ExceptionItem.severity == "high")) or 0,
         "decisions_awaiting": db.scalar(select(func.count()).select_from(Decision).where(
             Decision.status == "proposed")) or 0,
         "response_spend_30d": _r(spend)}
    return {"figures": f, "risks": confirmed, "data_gaps": [r for r in risks if r["data_gap"]],
            "customers": together["customers"], "flags": together["flags"]}


def _trim(r: dict) -> dict:
    return {k: r[k] for k in ("key", "part_id", "part_number", "description", "criticality", "plant_id", "plant_code",
                              "shortage_date", "units_short", "uom", "revenue_at_risk", "revenue_unknown", "customers",
                              "suppliers", "owner", "plan")} | {"margin_at_risk": r.get("margin_at_risk")}


def record_snapshot(db: Session, t: date, now: Optional[dict] = None) -> ExecSnapshot:
    """Upsert today's figures. Does not commit."""
    now = now or figures(db, t)
    snap = db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of == t)).first()
    if snap is None:
        snap = ExecSnapshot(as_of=t)
        db.add(snap)
    snap.figures = now["figures"]
    snap.top_risks = [_trim(r) for r in now["risks"][:TOP_N]]
    snap.source, snap.created_at = "refresh", utcnow()
    db.flush()
    return snap


def snapshot_on_or_before(db: Session, d: date) -> Optional[ExecSnapshot]:
    return db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of <= d)
                      .order_by(ExecSnapshot.as_of.desc()).limit(1)).first()


def changes(cur: dict, prev: Optional[dict]) -> dict:
    out = {}
    for k, (_, _, good) in FIGURES.items():
        a, b = cur.get(k), (prev or {}).get(k)
        if a is None or b is None:
            out[k] = None
            continue
        d = a - b
        out[k] = {"previous": b, "delta": _r(d), "pct": _r(d / b * 100, 1) if b else None,
                  "direction": "flat" if abs(d) < 1e-9 else "up" if d > 0 else "down",
                  "good": None if good is None or abs(d) < 1e-9 else (d < 0) == (good == "down")}
    return out


def trend(db: Session, t: date, days: int = 182) -> list[dict]:
    snaps = db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of > t - timedelta(days=days),
                                                  ExecSnapshot.as_of <= t).order_by(ExecSnapshot.as_of)).all()
    return [{"date": s.as_of.isoformat(), "source": s.source,
             **{k: s.figures.get(k) for k in ("revenue_at_risk", "parts_short", "parts_short_critical",
                                              "suppliers_high_risk", "exceptions_high",
                                              "single_source_revenue_per_day", "commodity_cost_per_day")}}
            for s in snaps]


def weekly(points: list[dict]) -> list[dict]:
    """The last point of each ISO week (so a chart is not dominated by days with many refreshes)."""
    by: dict[tuple[int, int], dict] = {}
    for p in points:
        by[date.fromisoformat(p["date"]).isocalendar()[:2]] = p
    return [by[k] for k in sorted(by)]


# =========================================================================== decision outcomes

def _window(d: Decision, sc: Optional[Scenario]) -> tuple[date, Optional[date]]:
    """(end of the window the plan is judged over, the shortage date it addressed)."""
    if sc is not None:
        start = date.fromisoformat(sc.frozen_inputs["start_date"])
        end = start + timedelta(days=int(sc.frozen_inputs["horizon_days"]) - 1)
        need = sc.results.get("outage", {}).get("first_shortage_date")
        return end, date.fromisoformat(need) if need else None
    return d.due_date + timedelta(days=NO_SCENARIO_WINDOW_DAYS), None


def _chosen(sc: Scenario, d: Decision) -> Optional[dict]:
    key = (d.details or {}).get("response_key")
    if not key:
        return None
    if key.startswith("plan"):
        return sc.results.get("plan")
    return next((x for x in sc.results.get("responses", []) if x.get("key") == key), None)


def decision_outcomes(db: Session, t: date) -> dict:
    from .planning import replay
    parts = {p.id: p for p in db.scalars(select(Part))}
    plants = {p.id: p for p in db.scalars(select(Plant))}
    replays: dict[int, dict] = {}
    rows = []
    q = select(Decision).where(Decision.status.in_(("approved", "completed", "verified"))).order_by(Decision.id.desc())
    for d in db.scalars(q):
        sc = db.get(Scenario, d.scenario_id) if d.scenario_id else None
        end, need = _window(d, sc)
        approved = min((d.approved_at or d.created_at).date(), t)
        checked_to = min(t, end)
        snaps = db.scalars(select(InventorySnapshot).where(
            InventorySnapshot.part_id == d.part_id, InventorySnapshot.plant_id == d.plant_id,
            InventorySnapshot.as_of >= approved, InventorySnapshot.as_of <= checked_to)
            .order_by(InventorySnapshot.as_of)).all()
        stockout = next((s for s in snaps if s.usable_qty <= 0), None)
        planned_units = None
        if sc is not None:
            ch = _chosen(sc, d)
            base = (sc.results.get("outage") or {}).get("ending_backlog")
            if ch is not None and base is not None:
                planned_units = max(base - (ch.get("ending_backlog") or 0), 0)
        if sc is None and d.allocated_qty:
            planned_units = d.allocated_qty  # no scenario: the quantity the plan brought in
        units_covered, evidence = planned_units, []
        outcome = None
        inc = db.get(Incident, d.incident_id) if d.incident_id else None
        if inc is not None and sc is not None:
            rp = replays.get(inc.id) or replays.setdefault(inc.id, replay(db, inc))
            part_rp = next((p for p in rp["parts"] if p["scenario_id"] == sc.id), None)
            if rp["actuals_known"] and part_rp is not None:
                pick = next((o for o in part_rp["options"] if o["chosen"]), None)
                if pick is not None:
                    units_covered = part_rp["units_avoided"]
                    left = pick["replayed_peak_backlog"] or 0
                    evidence.append(f"Replay with the real restart date: {part_rp['verdict']}")
                    outcome = "worked" if left <= 0 else "fell_short"
        if stockout is not None:
            outcome = "fell_short"
            evidence.insert(0, f"Stock ran out at {plants[d.plant_id].code} on {day(stockout.as_of)}.")
        elif outcome is None:
            if t < end:
                outcome = "too_early"
                evidence.append(f"The plan runs to {day(end)}; no stock-out recorded so far.")
            elif not snaps:
                outcome = "no_data"
                evidence.append(f"No stock was recorded at {plants[d.plant_id].code} between {day(approved)} "
                                f"and {day(end)}, so the outcome cannot be checked.")
            else:
                outcome = "worked"
                low = min(snaps, key=lambda s: s.usable_qty)
                evidence.append(f"No stock-out recorded to {day(end)} ({plural(len(snaps), 'stock count')}; lowest "
                                f"{low.usable_qty:g} on {day(low.as_of)}).")
        revenue = None
        if units_covered:
            revenue = CH.downstream(db, d.part_id, d.plant_id, units_covered)["revenue_at_risk"]
        rows.append({"decision_id": d.id, "part_id": d.part_id, "part_number": parts[d.part_id].part_number,
                     "plant_code": plants[d.plant_id].code, "label": _decision_label(d), "option": d.option,
                     "status": d.status, "owner": d.owner, "approved_on": approved.isoformat(),
                     "approved_by": d.approved_by, "shortage_date_addressed": _iso(need), "window_end": end.isoformat(),
                     "cost": _r(d.estimated_cost), "units_covered": _r(units_covered, 0) if units_covered is not None else None,
                     "revenue_protected": revenue, "outcome": outcome, "evidence": evidence,
                     "incident_id": d.incident_id, "verification_note": d.verification_note})
    judged = [r for r in rows if r["outcome"] in ("worked", "fell_short")]
    worked = [r for r in judged if r["outcome"] == "worked"]
    return {"as_of": t.isoformat(), "decisions": rows,
            "summary": {"judged": len(judged), "worked": len(worked),
                        "fell_short": len(judged) - len(worked),
                        "too_early": sum(1 for r in rows if r["outcome"] == "too_early"),
                        "no_data": sum(1 for r in rows if r["outcome"] == "no_data"),
                        "success_rate_pct": _r(len(worked) / len(judged) * 100, 0) if judged else None,
                        "cost": _r(sum(r["cost"] or 0 for r in judged)),
                        "revenue_protected": _r(sum(r["revenue_protected"] or 0 for r in worked))}}


# =========================================================================== dashboard

def _by_supplier(risks: list[dict]) -> list[dict]:
    by: dict[str, dict] = {}
    for r in risks:
        for s in r["suppliers"] or ["(no approved source)"]:
            x = by.setdefault(s, {"supplier": s, "revenue_at_risk": 0.0, "parts": 0})
            x["revenue_at_risk"] += (r["revenue_at_risk"] or 0) / max(len(r["suppliers"]), 1)
            x["parts"] += 1
    out = sorted(by.values(), key=lambda x: -x["revenue_at_risk"])
    for x in out:
        x["revenue_at_risk"] = _r(x["revenue_at_risk"])
    return out


def dashboard(db: Session, t: date) -> dict:
    now = figures(db, t)
    prev = snapshot_on_or_before(db, t - timedelta(days=CHANGE_DAYS))
    outcomes = decision_outcomes(db, t)
    incidents = [{"id": i.id, "title": i.title, "status": i.status, "start_date": i.start_date.isoformat(),
                  "supplier": i.site.supplier.name if i.site and i.site.supplier else None}
                 for i in db.scalars(select(Incident).where(Incident.status != "closed").order_by(Incident.start_date))]
    return {"as_of": t.isoformat(), "figures": now["figures"], "labels": {k: v[0] for k, v in FIGURES.items()},
            "compared_with": prev.as_of.isoformat() if prev else None,
            "changes": changes(now["figures"], prev.figures if prev else None),
            "top_risks": now["risks"][:TOP_N], "risks_total": len(now["risks"]), "data_gaps": now["data_gaps"],
            "by_customer": now["customers"], "by_supplier": _by_supplier(now["risks"]), "flags": now["flags"],
            "trend": weekly(trend(db, t)), "outcomes": outcomes, "incidents": incidents,
            "basis": "Revenue at risk = finished units the projected shortages (next 28 days) leave unbuilt x product "
                     "price; a product short of two parts counts once. Margin at risk applies each product's gross "
                     "margin. Shortages that rest on missing data (no stock count) are left out and listed as data "
                     "gaps to fix. Change is against the figures recorded on "
                     f"{day(prev.as_of) if prev else 'no earlier date'}."}


# =========================================================================== monthly report

def month_bounds(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    return date(y, m, 1), date(y, m, monthrange(y, m)[1])


def available_months(db: Session, t: date) -> list[str]:
    first = db.scalar(select(func.min(ExecSnapshot.as_of)))
    out, d = [], date(t.year, t.month, 1)
    stop = date(first.year, first.month, 1) if first else d
    while d >= stop and len(out) < 24:
        out.append(f"{d.year:04d}-{d.month:02d}")
        d = (d - timedelta(days=1)).replace(day=1)
    return out


def _month_name(d: date) -> str:
    return d.strftime("%B %Y")


def _money(v) -> str:
    if v is None:
        return "-"
    a = abs(v)
    s = f"${a / 1e6:,.2f}M" if a >= 1e6 else f"${a / 1e3:,.1f}k" if a >= 1e4 else f"${a:,.0f}"
    return ("-" if v < 0 else "") + s


def _num(v) -> str:
    return "-" if v is None else f"{v:,.0f}"


def _fmt(k: str, v) -> str:
    return _money(v) if FIGURES[k][1] == "money" else _num(v)


def monthly_report(db: Session, month: str, t: date) -> dict:
    """Figures for a month: the live figures for the current month, otherwise the last snapshot in
    that month. Compared with the last snapshot of the month before."""
    first, last = month_bounds(month)
    if first > t:
        raise ValueError("That month has not started yet.")
    live = last >= t
    if live:
        now = figures(db, t)
        cur, risks, as_of = now["figures"], [_trim(r) for r in now["risks"][:TOP_N]], t
    else:
        snap = snapshot_on_or_before(db, last)
        if snap is None or snap.as_of < first:
            raise LookupError(f"No figures were recorded in {_month_name(first)}.")
        cur, risks, as_of = snap.figures, snap.top_risks, snap.as_of
    prev = snapshot_on_or_before(db, first - timedelta(days=1))
    ch = changes(cur, prev.figures if prev else None)
    outs = decision_outcomes(db, t)
    in_month = [r for r in outs["decisions"] if first.isoformat() <= r["approved_on"] <= last.isoformat()]
    judged_recent = [r for r in outs["decisions"] if r["outcome"] in ("worked", "fell_short")
                     and r["window_end"] >= (first - timedelta(days=60)).isoformat() and r["window_end"] <= last.isoformat()]
    decisions = sorted({r["decision_id"]: r for r in in_month + judged_recent}.values(), key=lambda r: r["approved_on"],
                       reverse=True)
    inc = db.scalars(select(Incident).where(Incident.start_date <= last).order_by(Incident.start_date)).all()
    incidents = [{"id": i.id, "title": i.title, "start_date": i.start_date.isoformat(),
                  "status": "closed" if i.closed_at and i.closed_at.date() <= last else "open",
                  "closed_on": _iso(i.closed_at.date()) if i.closed_at and i.closed_at.date() <= last else None}
                 for i in inc if i.closed_at is None or i.closed_at.date() >= first]
    tr = weekly([p for p in trend(db, last, days=7 * 13 + 1)])

    summary = []
    rar, c = cur.get("revenue_at_risk"), ch.get("revenue_at_risk")
    if c:
        word = "up" if c["delta"] > 0 else "down" if c["delta"] < 0 else "unchanged"
        summary.append(f"Revenue at risk over the next 28 days is {_money(rar)}"
                       + (f", {word} {_money(abs(c['delta']))} since {day(prev.as_of)}."
                          if word != "unchanged" else f", unchanged since {day(prev.as_of)}."))
    else:
        summary.append(f"Revenue at risk over the next 28 days is {_money(rar)}.")
    if cur.get("margin_at_risk"):
        summary.append(f"Margin at risk is {_money(cur['margin_at_risk'])}"
                       + (" (some products have no margin on record, so this is a lower bound)."
                          if cur.get("margin_unknown") else "."))
    summary.append(f"{plural(cur.get('parts_short', 0), 'part')} may run short in the next 28 days, "
                   f"{cur.get('parts_short_critical', 0)} of them critical"
                   + (f", {cur['parts_short_forecast_only']} only against forecast."
                      if cur.get("parts_short_forecast_only") else "."))
    if cur.get("data_gaps"):
        summary.append(f"{plural(cur['data_gaps'], 'more shortage')} {'rests' if cur['data_gaps'] == 1 else 'rest'} on "
                       f"missing data (no stock count) and {'is' if cur['data_gaps'] == 1 else 'are'} left out of these "
                       f"figures until the stock is counted ({_money(cur.get('revenue_unconfirmed'))} of revenue if real).")
    if risks:
        r = risks[0]
        summary.append(f"Biggest risk: {r['part_number']} at {r['plant_code']}, short from {day(r['shortage_date'])}, "
                       f"{_money(r['revenue_at_risk'])} of revenue"
                       + (f" ({', '.join(r['customers'][:3])})" if r["customers"] else "")
                       + (f"; plan in place: {r['plan']['label']} ({r['plan']['status']})." if r.get("plan")
                          else "; no plan approved yet."))
    if decisions:
        w = sum(1 for r in decisions if r["outcome"] == "worked")
        fs = sum(1 for r in decisions if r["outcome"] == "fell_short")
        te = sum(1 for r in decisions if r["outcome"] == "too_early")
        summary.append(f"Decisions: {w} worked, {fs} fell short, {te} too early to judge; "
                       f"{_money(sum(r['cost'] or 0 for r in in_month))} approved this month.")
    summary.append(f"{plural(cur.get('suppliers_high_risk', 0), 'supplier')} at high or critical risk; "
                   f"{plural(cur.get('incidents_open', 0), 'incident')} open; {plural(cur.get('actions_overdue', 0), 'supplier action')} overdue.")
    return {"month": month, "title": f"Supply risk report - {_month_name(first)}", "period_start": first.isoformat(),
            "period_end": last.isoformat(), "as_of": as_of.isoformat(), "live": live,
            "compared_with": prev.as_of.isoformat() if prev else None,
            "figures": cur, "changes": ch, "labels": {k: v[0] for k, v in FIGURES.items()},
            "formatted": {k: _fmt(k, cur.get(k)) for k in FIGURES},
            "summary": summary, "top_risks": risks, "decisions": decisions, "incidents": incidents, "trend": tr,
            "generated_at": utcnow().isoformat(timespec="seconds")}


# --------------------------------------------------------------------------- PDF

INK, MUTED, LINE, ACCENT, GOOD, BAD, PANEL = "#1f2933", "#5f6b7a", "#d5dce4", "#2f5d8a", "#2e7d4f", "#b3261e", "#f3f6f9"
TILES = ("revenue_at_risk", "parts_short", "single_source_revenue_per_day", "suppliers_high_risk")
OUTCOME_LABEL = {"worked": "Worked", "fell_short": "Fell short", "too_early": "Too early", "no_data": "No data"}


def _change_text(c: Optional[dict], kind: str) -> tuple[str, str]:
    if not c:
        return "no earlier figure", MUTED
    if c["direction"] == "flat":
        return "no change", MUTED
    amt = _money(abs(c["delta"])) if kind == "money" else f"{abs(c['delta']):,.0f}"
    arrow = "up" if c["direction"] == "up" else "down"
    return f"{arrow} {amt}" + (f" ({abs(c['pct']):.0f}%)" if c["pct"] is not None else ""), \
        MUTED if c["good"] is None else GOOD if c["good"] else BAD


def _table(doc, x: float, y: float, cols: list[tuple[str, float, str]], rows: list[list[str]], size: float = 8.5,
           bottom: float = 740) -> float:
    from .pdf import fit
    doc.rect(x, y, sum(w for _, w, _ in cols), 16, fill=PANEL)
    cx = x
    for name, w, align in cols:
        doc.text(cx + (w - 4 if align == "right" else 4), y + 4, name, size, bold=True, color=MUTED, align=align)
        cx += w
    y += 16
    for r in rows:
        if y > bottom:
            doc.new_page()
            y = 48
        cx = x
        for (name, w, align), v in zip(cols, r):
            doc.text(cx + (w - 4 if align == "right" else 4), y + 4, fit(v, w - 8, size), size, align=align)
            cx += w
        y += 15
        doc.line(x, y, x + sum(w for _, w, _ in cols), y, LINE)
    return y + 10


def report_pdf(rep: dict, author: str = "") -> bytes:
    from .pdf import PAGE_W, Doc, fit
    doc = Doc(rep["title"], author)
    m = 48
    width = PAGE_W - 2 * m
    doc.rect(0, 0, PAGE_W, 6, fill=ACCENT)
    doc.text(m, 34, rep["title"], 20, bold=True)
    sub = (f"Figures as of {rep['as_of']}" + (" (live)" if rep["live"] else "")
           + (f" · compared with {rep['compared_with']}" if rep["compared_with"] else " · no earlier month to compare with"))
    doc.text(m, 60, sub, 9.5, color=MUTED)

    # headline tiles
    y, gap = 84, 10
    tw = (width - gap * 3) / 4
    for i, k in enumerate(TILES):
        x = m + i * (tw + gap)
        doc.rect(x, y, tw, 70, fill=PANEL)
        doc.text(x + 10, y + 9, fit(rep["labels"][k], tw - 20, 7.5), 7.5, color=MUTED)
        doc.text(x + 10, y + 24, rep["formatted"][k], 18, bold=True)
        txt, col = _change_text(rep["changes"].get(k), FIGURES[k][1])
        doc.text(x + 10, y + 52, txt, 8, color=col)
    y += 92

    doc.text(m, y, "Summary", 12, bold=True)
    y += 20
    for s in rep["summary"]:
        doc.text(m + 2, y, "•", 10, color=ACCENT)
        y = doc.paragraph(m + 14, y, s, width - 14, 9.5) + 3
    y += 8

    # trend chart: weekly revenue at risk
    pts = [p for p in rep["trend"] if p.get("revenue_at_risk") is not None]
    doc.text(m, y, "Revenue at risk, week by week", 12, bold=True)
    y += 20
    ch_h = 120
    if pts:
        top = max(p["revenue_at_risk"] for p in pts) or 1
        lw = 54
        doc.line(m + lw, y + ch_h, m + width, y + ch_h, "#9aa8b8")
        for frac in (0.5, 1.0):
            gy = y + ch_h - ch_h * frac
            doc.line(m + lw, gy, m + width, gy, LINE)
            doc.text(m + lw - 6, gy - 4, _money(top * frac), 7, color=MUTED, align="right")
        slot = (width - lw) / len(pts)
        bw = min(slot * 0.6, 28)
        for i, p in enumerate(pts):
            h = ch_h * p["revenue_at_risk"] / top
            bx = m + lw + i * slot + (slot - bw) / 2
            doc.rect(bx, y + ch_h - h, bw, max(h, 0.5), fill=ACCENT if i == len(pts) - 1 else "#8fb0cf")
            if i % max(1, len(pts) // 7) == 0 or i == len(pts) - 1:
                doc.text(bx + bw / 2, y + ch_h + 4, date.fromisoformat(p["date"]).strftime("%d %b"), 7, color=MUTED,
                         align="center")
        if any(p["source"] == "seed" for p in pts):
            doc.text(m, y + ch_h + 18, "Weeks before the app was in use are sample history.", 7, color=MUTED)
        y += ch_h + 34
    else:
        doc.text(m, y, "No weekly figures recorded yet.", 9, color=MUTED)
        y += 20

    # other figures
    doc.text(m, y, "Other figures", 12, bold=True)
    y += 18
    rest = [k for k in FIGURES if k not in TILES]
    half = (len(rest) + 1) // 2
    for col, keys in enumerate((rest[:half], rest[half:])):
        yy = y
        x = m + col * (width / 2 + 6)
        for k in keys:
            doc.text(x, yy, fit(rep["labels"][k], width / 2 - 110, 9), 9, color=MUTED)
            doc.text(x + width / 2 - 70, yy, rep["formatted"][k], 9, bold=True, align="right")
            txt, colr = _change_text(rep["changes"].get(k), FIGURES[k][1])
            doc.text(x + width / 2 - 62, yy + 1, fit(txt, 60, 7), 7, color=colr)
            yy += 15

    # page 2: lists
    doc.new_page()
    doc.rect(0, 0, PAGE_W, 6, fill=ACCENT)
    y = 30
    doc.text(m, y, f"Top {len(rep['top_risks'])} risks by revenue", 12, bold=True)
    y += 20
    rows = [[r["part_number"], r["plant_code"], r["shortage_date"] or "-",
             f"{r['units_short']:,.0f} {r['uom']}" if r["units_short"] else "recovers",
             _money(r["revenue_at_risk"]) + ("*" if r.get("revenue_unknown") else ""),
             ", ".join(r["customers"][:2]) or "-", ", ".join(r["suppliers"][:2]) or "-",
             f"{r['plan']['label']} ({r['plan']['status']})" if r.get("plan") else "none"]
            for r in rep["top_risks"]]
    if rows:
        y = _table(doc, m, y, [("Part", 70, "left"), ("Plant", 42, "left"), ("Short from", 58, "left"),
                               ("Short", 56, "right"), ("Revenue", 56, "right"), ("Customers", 82, "left"),
                               ("Supplier", 78, "left"), ("Plan", 74, "left")], rows)
        if any(r.get("revenue_unknown") for r in rep["top_risks"]):
            doc.text(m, y - 6, "* some products have no price, so this is a lower bound.", 7, color=MUTED)
            y += 6
    else:
        doc.text(m, y, "No parts are projected to run short.", 9, color=MUTED)
        y += 20

    y += 6
    doc.text(m, y, "Decisions and their outcomes", 12, bold=True)
    y += 20
    rows = [[f"#{r['decision_id']}", f"{r['part_number']}@{r['plant_code']}", r["label"], r["approved_on"],
             _money(r["cost"]), _money(r["revenue_protected"]) if r["revenue_protected"] is not None else "-",
             OUTCOME_LABEL[r["outcome"]]] for r in rep["decisions"]]
    if rows:
        y = _table(doc, m, y, [("#", 30, "left"), ("Part", 92, "left"), ("Plan", 130, "left"), ("Approved", 62, "left"),
                               ("Cost", 58, "right"), ("Covers", 64, "right"), ("Outcome", 80, "left")], rows)
        for r in rep["decisions"]:
            if r["evidence"]:
                if y > 740:
                    doc.new_page()
                    y = 48
                y = doc.paragraph(m, y, f"#{r['decision_id']}: {r['evidence'][0]}", width, 8, color=MUTED, leading=1.3) + 2
    else:
        doc.text(m, y, "No decisions approved or judged this month.", 9, color=MUTED)
        y += 20

    y += 10
    if y > 690:
        doc.new_page()
        y = 48
    doc.text(m, y, "Incidents in the month", 12, bold=True)
    y += 20
    rows = [[f"#{i['id']}", i["title"], i["start_date"], i["status"] + (f" {i['closed_on']}" if i["closed_on"] else "")]
            for i in rep["incidents"]]
    if rows:
        _table(doc, m, y, [("#", 30, "left"), ("Incident", 300, "left"), ("Started", 80, "left"),
                           ("Status at month end", width - 410, "left")], rows)
    else:
        doc.text(m, y, "No incidents.", 9, color=MUTED)

    n = len(doc.pages)
    for i, page in enumerate(doc.pages):
        foot = Doc()
        foot.text(m, 760, f"{rep['title']} · generated {rep['generated_at'].replace('T', ' ')} UTC", 7, color=MUTED)
        foot.text(PAGE_W - m, 760, f"Page {i + 1} of {n}", 7, color=MUTED, align="right")
        page.extend(foot.pages[0])
    return doc.render()


# --------------------------------------------------------------------------- Excel

def report_xlsx(rep: dict) -> bytes:
    from .xlsx import workbook
    summary_rows = [[rep["labels"][k], rep["figures"].get(k),
                     (rep["changes"].get(k) or {}).get("previous"), (rep["changes"].get(k) or {}).get("delta")]
                    for k in FIGURES]
    note = (f"Figures as of {rep['as_of']}" + (f", compared with {rep['compared_with']}" if rep["compared_with"] else "")
            + ". " + " ".join(rep["summary"]))
    sheets = [
        {"name": "Summary", "title": rep["title"], "note": note,
         "columns": ["Figure", {"name": "Value", "type": "number"}, {"name": "Previous", "type": "number"},
                     {"name": "Change", "type": "number"}],
         "rows": summary_rows},
        {"name": "Top risks", "columns": ["Part", "Description", "Plant", "Criticality", {"name": "Short from", "type": "date"},
                                          {"name": "Units short", "type": "number"}, "Unit",
                                          {"name": "Revenue at risk", "type": "money"}, "Customers", "Suppliers",
                                          "Owner", "Plan"],
         "rows": [[r["part_number"], r["description"], r["plant_code"], r["criticality"], r["shortage_date"],
                   r["units_short"], r["uom"], r["revenue_at_risk"], ", ".join(r["customers"]), ", ".join(r["suppliers"]),
                   r["owner"], f"{r['plan']['label']} ({r['plan']['status']})" if r.get("plan") else ""]
                  for r in rep["top_risks"]]},
        {"name": "Decisions", "columns": [{"name": "Decision", "type": "number"}, "Part", "Plant", "Plan",
                                          {"name": "Approved", "type": "date"}, "Owner", {"name": "Cost", "type": "money"},
                                          {"name": "Units covered", "type": "number"},
                                          {"name": "Revenue protected", "type": "money"}, "Outcome", "Evidence"],
         "rows": [[r["decision_id"], r["part_number"], r["plant_code"], r["label"], r["approved_on"], r["owner"], r["cost"],
                   r["units_covered"], r["revenue_protected"], OUTCOME_LABEL[r["outcome"]], " ".join(r["evidence"])]
                  for r in rep["decisions"]]},
        {"name": "Incidents", "columns": [{"name": "Incident", "type": "number"}, "Title",
                                          {"name": "Started", "type": "date"}, "Status at month end",
                                          {"name": "Closed", "type": "date"}],
         "rows": [[i["id"], i["title"], i["start_date"], i["status"], i["closed_on"]] for i in rep["incidents"]]},
        {"name": "Weekly trend", "columns": [{"name": "Week ending", "type": "date"},
                                             {"name": "Revenue at risk", "type": "money"},
                                             {"name": "Parts short", "type": "number"},
                                             {"name": "High-risk suppliers", "type": "number"},
                                             {"name": "High exceptions", "type": "number"}, "Source"],
         "rows": [[p["date"], p["revenue_at_risk"], p["parts_short"], p["suppliers_high_risk"], p["exceptions_high"],
                   "sample history" if p["source"] == "seed" else "recorded"] for p in rep["trend"]]},
    ]
    return workbook(sheets)
