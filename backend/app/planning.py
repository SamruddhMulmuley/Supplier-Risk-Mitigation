"""Batch 9: planning ahead, not just reacting.

- Stress tests: take each supplier (or tier-2 company, or country) down on its own for N days, then
  all of them together, and rank what each one would cost in finished units and revenue.
- Safety stock: a recommended buffer per part and plant, from demand and lead-time variability
  plus a supplier-risk buffer for parts that have no ready backup.
- Dual sourcing: which parts most need a second source, and the quickest way to get one.
- Replay: the after-action review of a past incident, re-running the saved scenarios with the date
  the supplier really restarted.

Every number comes from the same rules as the rest of the app (chain.area_impact, the projection
engine, single points of failure, backup readiness), so a stress test agrees with the map and a
replay agrees with the original scenario when nothing changed.
"""
from __future__ import annotations

import copy
import math
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chain as CH, engine as E, evaluation as EV, services as S, signals as SG
from .models import (ApprovedSource, Decision, Incident, Part, Plant, ReceiptRecord, Scenario, StressTest, Supplier,
                     SupplierSite, Tier2Link)
from .text import plural

KINDS = ("suppliers", "tier2", "countries")
DEFAULT_TOP_N = 10
# safety stock
SERVICE_Z = {"A": 2.05, "B": 1.65, "C": 1.28}      # 98%, 95%, 90% cycle service level
SERVICE_PCT = {"A": 98, "B": 95, "C": 90}
RECOVERY_DAYS = {"A": 14, "B": 7, "C": 0}          # assumed time to recover a single-sourced part with no ready backup
RISK_UPLIFT = 1.5                                  # supplier in poor financial health or a high-risk country
HOLDING_RATE = 0.25                                # carrying cost per year, share of unit cost
MIN_LT_SAMPLES = 3
EXCESS_FACTOR = 2.0
# dual sourcing
RISK_POINTS = {"critical": 3, "high": 2, "medium": 1, "low": 0}
LEVEL_POINTS = {"high": 2, "medium": 1}
CRIT_POINTS = {"A": 2, "B": 1, "C": 0}
SOURCE_FLAGS = ("no_ready_source", "single_source", "shared_tier2", "single_supplier", "single_country")
# replay response-time targets (hours)
TARGET_HOURS = {"first_scenario": 4, "first_decision": 24, "approval": 8}

_r = CH._r


def _a(crit: str) -> str:
    return f"an {crit}" if crit == "A" else f"a {crit}"


# =========================================================================== stress tests

def _supplier_revenue(db: Session, t: date) -> dict[int, float]:
    """Revenue per day behind the parts each supplier is an approved source for (used to pick the top N)."""
    out: dict[int, float] = defaultdict(float)
    seen = set()
    for s in db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(CH.USABLE_STATUSES))):
        key = (s.site.supplier_id, s.part_id, s.plant_id)
        if key in seen:
            continue
        seen.add(key)
        out[s.site.supplier_id] += CH.exposure(db, s.part_id, s.plant_id, t)["revenue_per_day"] or 0
    return out


def stress_targets(db: Session, kind: str, t: date) -> list[dict]:
    """Every target that can be stressed, biggest first."""
    if kind == "suppliers":
        rev = _supplier_revenue(db, t)
        sups = [s for s in db.scalars(select(Supplier)) if s.id in rev]
        sups.sort(key=lambda s: (-rev[s.id], s.name))
        return [{"key": str(s.id), "label": s.name, "detail": ", ".join(x.code for x in s.sites),
                 "revenue_per_day": _r(rev[s.id])} for s in sups]
    if kind == "tier2":
        links = db.scalars(select(Tier2Link)).all()
        by: dict[str, list[Tier2Link]] = defaultdict(list)
        for x in links:
            by[x.tier2_code].append(x)
        rows = [{"key": c, "label": xs[0].tier2_name, "detail": f"{xs[0].city or ''} {xs[0].country or ''}".strip()
                 + f" · feeds {plural(len({x.site_id for x in xs}), 'site')}", "revenue_per_day": None} for c, xs in by.items()]
        return sorted(rows, key=lambda r: r["label"])
    if kind == "countries":
        sites = db.scalars(select(SupplierSite)).all()
        links = db.scalars(select(Tier2Link)).all()
        cs = sorted({(s.country or "").upper() for s in sites if s.country} | {(x.country or "").upper() for x in links if x.country})
        return [{"key": c, "label": c, "detail": f"{plural(sum(1 for s in sites if (s.country or '').upper() == c), 'supplier site')}",
                 "revenue_per_day": None} for c in cs]
    raise HTTPException(422, f"kind must be one of {', '.join(KINDS)}")


def _predicate(kind: str, keys: set[str]) -> Callable[[object], bool]:
    if kind == "suppliers":
        ids = {int(k) for k in keys}
        return lambda o: isinstance(o, SupplierSite) and o.supplier_id in ids
    if kind == "tier2":
        return lambda o: isinstance(o, Tier2Link) and o.tier2_code in keys
    up = {k.upper() for k in keys}
    # a country stress test is about buying from there: own plants are left running
    return lambda o: isinstance(o, (SupplierSite, Tier2Link)) and (o.country or "").upper() in up


def _row(key: str, label: str, r: dict) -> dict:
    aff = r["affected"]
    short = sorted([a for a in aff if a["part_units_short"]], key=lambda a: -a["part_units_short"])
    imp = r["impact"]
    return {"key": key, "label": label,
            "sites": [s["code"] for s in r["sites"]], "indirect_sites": r["indirect_sites"],
            "parts_affected": len(aff), "parts_covered": sum(1 for a in aff if a["covered"]),
            "parts_short": len(short), "part_units_short": _r(sum(a["part_units_short"] for a in short)),
            "finished_units_short": imp["finished_units_short"], "revenue_at_risk": imp["revenue_at_risk"],
            "customers": [c["customer"] for c in imp["customers"] if c["finished_units_short"]],
            "worst": [{"part_id": a["part_id"], "plant_id": a["plant_id"], "label": f"{a['part_number']}@{a['plant_code']}",
                       "units_short": a["part_units_short"], "days_of_cover": a["days_of_cover"]} for a in short[:4]],
            "first_short_after_days": min((a["days_of_cover"] or 0 for a in short), default=None)}



def run_stress_test(db: Session, kind: str, outage_days: int, t: date, keys: Optional[list[str]] = None,
                    top_n: int = DEFAULT_TOP_N) -> dict:
    if kind not in KINDS:
        raise HTTPException(422, f"kind must be one of {', '.join(KINDS)}")
    if not 1 <= outage_days <= 180:
        raise HTTPException(422, "outage_days must be 1 to 180")
    every = stress_targets(db, kind, t)
    labels = {x["key"]: x["label"] for x in every}
    if keys:
        unknown = [k for k in keys if k not in labels]
        if unknown:
            raise HTTPException(422, f"unknown {kind}: {', '.join(unknown)}")
        chosen = list(dict.fromkeys(keys))
    else:
        chosen = [x["key"] for x in every[:top_n]]
    if not chosen:
        raise HTTPException(422, "nothing to stress")
    rows = [_row(k, labels[k], CH.area_impact(db, _predicate(kind, {k}), outage_days, t)) for k in chosen]
    rows.sort(key=lambda x: (-(x["revenue_at_risk"] or 0), -(x["finished_units_short"] or 0), x["label"]))
    for i, x in enumerate(rows, 1):
        x["rank"] = i
    together = _row("all", "All at once", CH.area_impact(db, _predicate(kind, set(chosen)), outage_days, t))
    what = {"suppliers": "every site of the supplier", "tier2": "the tier-2 company, so every site that relies on it for "
            "the part", "countries": "every supplier site and tier-2 company in the country (your own plants keep running)"}[kind]
    return {"as_of": t.isoformat(), "kind": kind, "outage_days": outage_days, "targets": chosen, "rows": rows,
            "together": together,
            "basis": f"Each target on its own: {what} is down for {outage_days} days from today. A part with an "
                     "approved source outside the target is covered. Otherwise it runs short once its stock runs out: "
                     "(outage days - days of cover) x daily demand, passed to products and customers by usage share. "
                     "'All at once' takes every target down together; it is not the sum of the rows, because a part "
                     "covered by one target's backup can lose that backup too."}


def stress_out(x: StressTest, previous: Optional[StressTest] = None) -> dict:
    res = copy.deepcopy(x.results)
    if previous:
        prev = {r["key"]: r for r in previous.results["rows"]}
        for r in res["rows"]:
            p = prev.get(r["key"])
            r["previous_revenue_at_risk"] = p["revenue_at_risk"] if p else None
        res["together"]["previous_revenue_at_risk"] = previous.results["together"]["revenue_at_risk"]
    return {"id": x.id, "name": x.name, "kind": x.kind, "outage_days": x.outage_days, "targets": x.targets,
            "as_of": x.as_of.isoformat(), "created_by": x.created_by,
            "created_at": x.created_at.isoformat(timespec="seconds"),
            "previous": {"id": previous.id, "name": previous.name, "as_of": previous.as_of.isoformat()} if previous else None,
            **res}


def previous_run(db: Session, x: StressTest) -> Optional[StressTest]:
    return db.scalars(select(StressTest).where(StressTest.kind == x.kind, StressTest.outage_days == x.outage_days,
                                               StressTest.id < x.id).order_by(StressTest.id.desc())).first()


def stress_list_row(x: StressTest) -> dict:
    t = x.results["together"]
    top = x.results["rows"][0] if x.results["rows"] else None
    return {"id": x.id, "name": x.name, "kind": x.kind, "outage_days": x.outage_days, "targets": len(x.targets),
            "as_of": x.as_of.isoformat(), "created_by": x.created_by, "created_at": x.created_at.isoformat(timespec="seconds"),
            "revenue_at_risk_together": t["revenue_at_risk"], "finished_units_short_together": t["finished_units_short"],
            "worst": top["label"] if top else None, "worst_revenue_at_risk": top["revenue_at_risk"] if top else None}


# =========================================================================== safety stock

def _demand_stats(frozen: dict, t: date, days: int = CH.COVER_WINDOW_DAYS) -> tuple[Optional[float], float, int]:
    dem = frozen["demand"]
    if not dem:
        return None, 0.0, 0
    daily = [dem.get((t + timedelta(days=i)).isoformat(), 0.0) for i in range(days)]
    return statistics.fmean(daily), statistics.pstdev(daily), len(dem)


def _lead_time(db: Session, src: Optional[ApprovedSource], plant: Plant) -> dict:
    insp = plant.inspection_days or 0
    if src is None:
        return {"days": None, "sd": 0.0, "basis": "no approved source", "status": "unknown", "samples": 0}
    lts = [(r.received_date - r.order_date).days for r in db.scalars(select(ReceiptRecord).where(
        ReceiptRecord.site_id == src.site_id, ReceiptRecord.part_id == src.part_id,
        ReceiptRecord.plant_id == src.plant_id)) if r.order_date]
    if len(lts) >= MIN_LT_SAMPLES:
        return {"days": _r(statistics.fmean(lts) + insp, 1), "sd": _r(statistics.pstdev(lts), 1),
                "basis": f"order to receipt over {len(lts)} receipts from {src.site.code}, + {insp} d inspection",
                "status": "confirmed", "samples": len(lts)}
    if src.production_days is not None and src.transit_days is not None:
        return {"days": float(src.production_days + src.transit_days + insp), "sd": 0.0,
                "basis": f"{src.site.code} production {src.production_days} d + transit {src.transit_days} d + "
                         f"inspection {insp} d (fewer than {MIN_LT_SAMPLES} receipts, so no variability)",
                "status": "assumed", "samples": len(lts)}
    return {"days": None, "sd": 0.0, "basis": f"lead time of {src.site.code} unknown", "status": "unknown", "samples": len(lts)}


def _supplier_levels(db: Session, t: date) -> tuple[dict[int, str], dict[str, str], dict[int, str]]:
    fin = {r["supplier_id"]: r["level"] for r in SG.financial_watch(db, t)}
    latest = SG._latest_countries(db)
    country = {c: SG._country_level(cur) for c, (cur, _prev) in latest.items()}
    risk = {sid: a.assessed_risk for sid, a in EV.latest_assessments(db).items()}
    return fin, country, risk


def safety_stock(db: Session, t: date) -> dict:
    sp = {(x["part_id"], x["plant_id"]): x for x in CH.single_points(db, t)["items"]}
    fin, country, _ = _supplier_levels(db, t)
    rows = []
    for (part_id, plant_id), spx in sp.items():
        part, plant = db.get(Part, part_id), db.get(Plant, plant_id)
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == part_id,
                                                       ApprovedSource.plant_id == plant_id)).all()
        ready = [s for s in srcs if s.approval_status in CH.USABLE_STATUSES]
        primary = next((s for s in ready if s.role == "primary"), ready[0] if ready else None)
        frozen = S.gather_inputs(db, part_id, plant_id, t, CH.COVER_WINDOW_DAYS)
        d, sd_d, lines = _demand_stats(frozen, t)
        if not d:
            continue  # nothing to buffer
        lt = _lead_time(db, primary, plant)
        crit = part.criticality if part.criticality in SERVICE_Z else "B"
        z = SERVICE_Z[crit]
        stat = None if lt["days"] is None else z * math.sqrt(lt["days"] * sd_d ** 2 + d ** 2 * lt["sd"] ** 2)
        # supplier-risk buffer: only where losing the source cannot be bridged by another approved one
        keys = {f["key"] for f in spx["flags"]}
        risk_days, risk_basis = 0.0, "another approved source can cover: no supplier-risk buffer"
        if keys & {"no_ready_source", "single_source", "shared_tier2"}:
            if "shared_tier2" in keys:
                risk_days = RECOVERY_DAYS[crit]
                risk_basis = (f"every source depends on the same tier-2 company: {risk_days} d assumed recovery "
                              f"for {_a(crit)} part")
            else:
                rd = S.backup_readiness_for(db, part_id, plant_id, start=t)
                days = [(b["earliest_backup_usable_day"], b["site_code"]) for b in rd.get("backups", [])
                        if b.get("earliest_backup_usable_day")]
                if days:
                    n, code = min(days)
                    risk_days = float(max(n - 1, 0))
                    risk_basis = f"stock to last until backup {code} is first usable (day {n})"
                else:
                    risk_days = RECOVERY_DAYS[crit]
                    risk_basis = (f"no backup ready: {risk_days} d assumed recovery for {_a(crit)} part"
                                  if risk_days else "no backup ready, but C parts carry no supplier-risk buffer")
            if primary and risk_days:
                why = []
                if fin.get(primary.site.supplier_id) == "high":
                    why.append(f"{primary.site.supplier.name} is in poor financial health")
                if country.get((primary.site.country or "").upper()) == "high":
                    why.append(f"{primary.site.country} is a high-risk country")
                if why:
                    risk_days *= RISK_UPLIFT
                    risk_basis += f"; x{RISK_UPLIFT:g} because " + " and ".join(why)
        rec = None if stat is None else stat + risk_days * d
        proj = E.project("Current plan", t, CH.COVER_WINDOW_DAYS,
                         frozen["opening_usable"] or 0.0, S._demand(frozen), S._receipts(frozen["receipts"]))
        low_row = min(proj.rows, key=lambda r: r.closing_on_hand - r.backlog)
        lowest = low_row.closing_on_hand - low_row.backlog
        # a plan that already goes short is a shortage (Daily Exceptions), not a buffer question:
        # the buffer gap is measured from zero
        if rec is None:
            status, gap = "unknown", None
        elif max(lowest, 0) < rec:
            status, gap = "below", rec - max(lowest, 0)
        elif rec > 0 and lowest > EXCESS_FACTOR * rec:
            status, gap = "excess", lowest - rec
        else:
            status, gap = "ok", 0.0
        uc = part.unit_cost or 0
        carrying = None if rec is None or not uc else rec * uc * HOLDING_RATE
        excess_saving = gap * uc * HOLDING_RATE if status == "excess" and uc else None
        rows.append({
            "part_id": part_id, "part_number": part.part_number, "description": part.description, "criticality": crit,
            "plant_id": plant_id, "plant_code": plant.code, "service_level_pct": SERVICE_PCT[crit], "z": z,
            "demand_per_day": _r(d, 1), "demand_sd": _r(sd_d, 1), "demand_lines": lines,
            "lead_time_days": lt["days"], "lead_time_sd": lt["sd"], "lead_time_basis": lt["basis"],
            "lead_time_status": lt["status"], "primary_site": primary.site.code if primary else None,
            "statistical_units": _r(stat, 0), "risk_days": _r(risk_days, 1), "risk_units": _r(risk_days * d, 0),
            "risk_basis": risk_basis, "flags": [f["label"] for f in spx["flags"]],
            "recommended_units": _r(rec, 0), "recommended_days": _r(rec / d, 1) if rec is not None else None,
            "lowest_projected": _r(lowest, 0), "lowest_on": low_row.date.isoformat(),
            "usable_now": frozen["opening_usable"], "goes_short": lowest < 0, "status": status, "gap_units": _r(gap, 0),
            "unit_cost": part.unit_cost, "carrying_cost_per_year": _r(carrying, 0),
            "gap_cost_per_year": _r(gap * uc * HOLDING_RATE, 0) if status == "below" and uc else None,
            "excess_saving_per_year": _r(excess_saving, 0)})
    order = {"below": 0, "unknown": 1, "excess": 2, "ok": 3}
    rows.sort(key=lambda r: (order[r["status"]], {"A": 0, "B": 1, "C": 2}[r["criticality"]],
                             -(r["gap_units"] or 0) * (r["unit_cost"] or 0), r["part_number"], r["plant_code"]))
    return {"as_of": t.isoformat(), "items": rows,
            "counts": {k: sum(1 for r in rows if r["status"] == k) for k in order},
            "carrying_cost_per_year": _r(sum(r["carrying_cost_per_year"] or 0 for r in rows), 0),
            "gap_cost_per_year": _r(sum(r["gap_cost_per_year"] or 0 for r in rows), 0),
            "excess_saving_per_year": _r(sum(r["excess_saving_per_year"] or 0 for r in rows), 0),
            "basis": "Recommended = statistical buffer + supplier-risk buffer. Statistical = z x sqrt(lead time x demand SD² "
                     "+ demand² x lead-time SD²), with z for 98% (A), 95% (B) or 90% (C) service. Demand is the next 28 "
                     "days; lead time is order to receipt from past receipts plus inspection. The supplier-risk buffer "
                     "covers the days until a backup can ship, or an assumed recovery time when there is none. It is "
                     "compared with the lowest stock the current plan reaches in the next 28 days (a plan that already "
                     "goes short counts as zero: that shortage is in Daily Exceptions). Excess = more than twice the "
                     f"recommendation at the low point. Carrying cost = units x unit cost x {HOLDING_RATE:.0%} a year."}


# =========================================================================== dual sourcing

def dual_sourcing(db: Session, t: date) -> dict:
    sp = CH.single_points(db, t)["items"]
    fin, country, risk = _supplier_levels(db, t)
    approved_elsewhere: dict[int, list[ApprovedSource]] = defaultdict(list)
    for s in db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(CH.USABLE_STATUSES))):
        approved_elsewhere[s.part_id].append(s)
    rows = []
    for x in sp:
        keys = [f["key"] for f in x["flags"] if f["key"] in SOURCE_FLAGS]
        if not keys:
            continue
        srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == x["part_id"],
                                                       ApprovedSource.plant_id == x["plant_id"])).all()
        ready = [s for s in srcs if s.approval_status in CH.USABLE_STATUSES]
        listed = [s for s in srcs if s.approval_status in CH.LISTED_STATUSES]
        not_ready = [s for s in listed if s not in ready]
        main = next((s for s in ready if s.role == "primary"), ready[0] if ready else (listed[0] if listed else None))
        why = [f["label"] for f in x["flags"]]
        pts = x["score"] + CRIT_POINTS.get(x["criticality"], 0)
        if main:
            sup = main.site.supplier
            rk = risk.get(sup.id)
            if RISK_POINTS.get(rk or "", 0):
                pts += RISK_POINTS[rk]
                why.append(f"{sup.name} assessed {rk} risk")
            fl = fin.get(sup.id)
            if fl in LEVEL_POINTS:
                pts += LEVEL_POINTS[fl]
                why.append(f"{sup.name} financial health {fl}")
            cl = country.get((main.site.country or "").upper())
            if cl in LEVEL_POINTS:
                pts += LEVEL_POINTS[cl]
                why.append(f"{main.site.country} country risk {cl}")
        shared = set(x["shared_tier2"])
        site_ids = {s.site_id for s in srcs}
        # quickest route to a second source
        steps = []
        for s in not_ready:
            t2 = {l.tier2_code for l in CH.tier2_for_site(db, s.site_id) if l.part_id in (None, x["part_id"])}
            if shared and t2 & shared:
                steps.append({"kind": "same_tier2", "site_code": s.site.code,
                              "text": f"{s.site.code} is being qualified ({s.approval_status}) but relies on the same "
                                      "tier-2 company, so it would not remove the risk"})
            else:
                steps.append({"kind": "finish", "site_code": s.site.code,
                              "text": f"Finish qualifying {s.site.code} ({s.site.supplier.name}, {s.approval_status})"
                                      + (f": about {s.requalification_days} d to requalify" if s.requalification_days else "")})
        for s in approved_elsewhere[x["part_id"]]:
            if s.site_id in site_ids or s.plant_id == x["plant_id"]:
                continue
            site_ids.add(s.site_id)
            t2 = {l.tier2_code for l in CH.tier2_for_site(db, s.site_id) if l.part_id in (None, x["part_id"])}
            if shared and t2 & shared:
                steps.append({"kind": "same_tier2", "site_code": s.site.code,
                              "text": f"{s.site.code} is approved for this part at {s.plant.code}, but relies on the "
                                      "same tier-2 company, so extending it would not remove the risk"})
                continue
            steps.append({"kind": "extend", "site_code": s.site.code,
                          "text": f"Extend {s.site.code} ({s.site.supplier.name}): already approved for this part at "
                                  f"{s.plant.code}"})
        if shared:
            names = ", ".join(sorted({l.tier2_name for l in db.scalars(select(Tier2Link)) if l.tier2_code in shared}))
            steps.append({"kind": "tier2", "site_code": None,
                          "text": f"Ask the sources to qualify a second material supplier besides {names}"})
        if not any(st["kind"] in ("finish", "extend") for st in steps):
            if shared:
                text = "Find a new source that does not rely on the same tier-2 company"
            elif "single_country" in keys and len(ready) > 1:
                text = f"Add a source outside {x['countries'][0]}: every approved source is there"
            elif "single_supplier" in keys and len(ready) > 1:
                text = f"Add a source from another supplier than {main.site.supplier.name}"
            elif len(site_ids) > 1 or any(st["kind"] == "same_tier2" for st in steps):
                text = "Find a new source"
            else:
                text = "Find a new source: no other site on file makes this part"
            steps.append({"kind": "new", "site_code": None, "text": text})
        level = "high" if pts >= 8 else "medium" if pts >= 5 else "low"
        rows.append({"part_id": x["part_id"], "part_number": x["part_number"], "description": x["description"],
                     "criticality": x["criticality"], "plant_id": x["plant_id"], "plant_code": x["plant_code"],
                     "sources": [s["site_code"] for s in x["sources"] if s["approval_status"] in CH.USABLE_STATUSES],
                     "points": pts, "level": level, "why": why, "steps": steps,
                     "revenue_per_day": x["revenue_per_day"], "customers": x["customers"],
                     "days_of_cover": x["days_of_cover"]})
    rows.sort(key=lambda r: (-r["points"], -(r["revenue_per_day"] or 0), r["part_number"], r["plant_code"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return {"as_of": t.isoformat(), "items": rows,
            "counts": {k: sum(1 for r in rows if r["level"] == k) for k in ("high", "medium", "low")},
            "basis": "Points = single-point weight (no approved source 4, single source 3, shared tier-2 3, one "
                     "supplier 2, one country 1) + part criticality (A 2, B 1) + the main supplier's risk "
                     "(assessed critical 3, high 2, medium 1; financial health high 2, medium 1; country risk high 2, "
                     "medium 1). High = 8 or more, medium = 5 or more. Ties go to the larger revenue per day."}


# =========================================================================== replay a past disruption

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _hours(a: Optional[datetime], b: Optional[datetime]) -> Optional[float]:
    return None if a is None or b is None else round((b - a).total_seconds() / 3600, 1)


def _actual_sites(db: Session, i: Incident) -> list[dict]:
    out = []
    rows = [(i.site, i.expected_restart_date, i.actual_restart_date, i.restart_to_ship_days)] + \
        [(x.site, x.expected_restart_date, x.actual_restart_date, x.restart_to_ship_days) for x in i.extra_sites]
    for site, exp, act, ship in rows:
        first = db.scalars(select(ReceiptRecord.received_date).where(
            ReceiptRecord.site_id == site.id, ReceiptRecord.received_date > i.start_date)
            .order_by(ReceiptRecord.received_date)).first()
        out.append({"site_id": site.id, "site_code": site.code, "expected_restart": S._iso(exp),
                    "actual_restart": S._iso(act), "late_days": (act - exp).days if act and exp else None,
                    "first_receipt_after_start": S._iso(first), "restart_to_ship_days": ship})
    return out


def _with_actuals(frozen: dict, actual: dict[int, Optional[str]]) -> dict:
    f = copy.deepcopy(frozen)
    for o in S._outages(f):
        a = actual.get(o["site_id"])
        if a:
            o["expected_restart"] = a
    return f


def replay(db: Session, i: Incident) -> dict:
    sites = _actual_sites(db, i)
    actual = {s["site_id"]: s["actual_restart"] for s in sites}
    known = any(actual.values())
    scenarios = db.scalars(select(Scenario).where(Scenario.incident_id == i.id).order_by(Scenario.id)).all()
    decisions = db.scalars(select(Decision).where(Decision.incident_id == i.id).order_by(Decision.id)).all()
    # the latest scenario per part/plant is the one the team acted on
    latest: dict[tuple[int, int], Scenario] = {}
    for sc in scenarios:
        latest[(sc.part_id, sc.plant_id)] = sc
    chosen: dict[int, set[str]] = defaultdict(set)
    for d in decisions:
        if d.scenario_id and d.status != "rejected" and d.details and d.details.get("response_key"):
            k = d.details["response_key"]
            chosen[d.scenario_id].add("plan" if k.startswith("plan:") else k)
    parts = []
    for (part_id, plant_id), sc in latest.items():
        planned = sc.results
        again = S.compute_outage_scenario(_with_actuals(sc.frozen_inputs, actual)) if known else planned
        plan_opts = {o["key"]: o for o in planned["costs"]["options"]}
        peak = lambda res, key: (res["outage"] if key == "outage" else res["plan"] if key == "plan" else
                                 next(x for x in res["responses"] if x["key"] == key)).get("peak_backlog")  # noqa: E731
        opts = []
        for o in again["costs"]["options"]:
            p = plan_opts.get(o["key"], {})
            opts.append({"key": o["key"], "label": o["label"], "chosen": o["key"] in chosen[sc.id],
                         "planned_peak_backlog": peak(planned, o["key"]) if o["key"] in plan_opts else None,
                         "replayed_peak_backlog": peak(again, o["key"]),
                         "planned_ending_backlog": p.get("ending_backlog"), "replayed_ending_backlog": o["ending_backlog"],
                         "planned_first_shortage": p.get("first_shortage_date"),
                         "replayed_first_shortage": o["first_shortage_date"],
                         "planned_total_cost": p.get("total_cost"), "replayed_total_cost": o["total_cost"]})
        part = db.get(Part, part_id)
        pick = next((o for o in opts if o["chosen"]), None)
        nothing = next(o for o in opts if o["key"] == "outage")
        if pick is None:
            verdict = "No decision was recorded from this scenario."
        elif (pick["replayed_peak_backlog"] or 0) <= 0:
            verdict = f"The chosen response ({pick['label']}) still prevents any shortage with the real restart date."
        elif (pick["replayed_peak_backlog"] or 0) > (pick["planned_peak_backlog"] or 0):
            verdict = (f"With the real restart date the chosen response ({pick['label']}) leaves {pick['replayed_peak_backlog']:g} "
                       f"short at the peak, against {pick['planned_peak_backlog'] or 0:g} planned.")
        else:
            verdict = f"The chosen response ({pick['label']}) did as planned: {pick['replayed_peak_backlog']:g} short at the peak."
        avoided = None if pick is None else _r((nothing["replayed_peak_backlog"] or 0) - (pick["replayed_peak_backlog"] or 0), 0)
        parts.append({"scenario_id": sc.id, "part_id": part_id, "part_number": part.part_number, "plant_id": plant_id,
                      "plant_code": db.get(Plant, plant_id).code, "start_date": sc.frozen_inputs["start_date"],
                      "horizon_days": sc.frozen_inputs["horizon_days"], "options": opts, "verdict": verdict,
                      "units_avoided": avoided})
    # timeline and response times
    events = [{"at": i.created_at.isoformat(timespec="minutes"), "what": "Incident recorded", "who": i.created_by}]
    for sc in scenarios:
        events.append({"at": sc.created_at.isoformat(timespec="minutes"), "who": sc.created_by,
                       "what": f"Scenario #{sc.id} run for {db.get(Part, sc.part_id).part_number}@{db.get(Plant, sc.plant_id).code}"})
    for d in decisions:
        lbl = (d.details or {}).get("label") or d.option.replace("_", " ")
        events.append({"at": d.created_at.isoformat(timespec="minutes"), "who": d.proposed_by, "what": f"Decision #{d.id} proposed: {lbl}"})
        for when, who, verb in ((d.approved_at, d.approved_by, "approved" if d.status != "rejected" else "rejected"),
                                (d.completed_at, d.owner, "completed"), (d.verified_at, d.verified_by, "verified")):
            if when:
                events.append({"at": when.isoformat(timespec="minutes"), "who": who or "", "what": f"Decision #{d.id} {verb}"})
    for s in sites:
        if s["actual_restart"]:
            events.append({"at": s["actual_restart"], "who": "", "what": f"{s['site_code']} restarted"
                           + (f" ({s['late_days']:+d} d against plan)" if s["late_days"] is not None else "")})
    if i.closed_at:
        events.append({"at": i.closed_at.isoformat(timespec="minutes"), "who": "", "what": "Incident closed"})
    events.sort(key=lambda e: e["at"])
    approvals = [_hours(d.created_at, d.approved_at) for d in decisions if d.approved_at]
    times = {"first_scenario": _hours(i.created_at, scenarios[0].created_at) if scenarios else None,
             "first_decision": _hours(i.created_at, decisions[0].created_at) if decisions else None,
             "approval": max(approvals) if approvals else None,
             "to_close": _hours(i.created_at, i.closed_at)}
    lessons = []
    for s in sites:
        if s["late_days"]:
            lessons.append(f"{s['site_code']} restarted {plural(abs(s['late_days']), 'day')} {'late' if s['late_days'] > 0 else 'early'} "
                           f"({s['expected_restart']} planned, {s['actual_restart']} actual).")
        elif not s["actual_restart"]:
            hint = f" The first receipt after the outage arrived {s['first_receipt_after_start']}." if s["first_receipt_after_start"] else ""
            lessons.append(f"Record when {s['site_code']} really restarted to replay the plan.{hint}")
    for k, label in (("first_scenario", "First scenario"), ("first_decision", "First decision"), ("approval", "Slowest approval")):
        if times[k] is not None and times[k] > TARGET_HOURS[k]:
            lessons.append(f"{label} took {times[k]:g} h, over the {TARGET_HOURS[k]} h target.")
    for p in parts:
        lessons.append(f"{p['part_number']}@{p['plant_code']}: {p['verdict']}")
    return {"incident_id": i.id, "title": i.title, "status": i.status, "start_date": i.start_date.isoformat(),
            "sites": sites, "actuals_known": known, "parts": parts, "timeline": events,
            "response_hours": times, "targets_hours": TARGET_HOURS, "lessons": lessons,
            "basis": "Replay re-runs each part's latest saved scenario on its frozen inputs, changing only the restart "
                     "date of each site to the date it really restarted. Stock, demand and open POs stay as they were "
                     "when the scenario was run, so the difference is the effect of the late (or early) restart alone."}


def set_actuals(db: Session, i: Incident, rows: list[dict]) -> dict:
    by_site = {i.site_id: i, **{x.site_id: x for x in i.extra_sites}}
    changes = {}
    for r in rows:
        tgt = by_site.get(r["site_id"])
        if tgt is None:
            raise HTTPException(422, f"site {r['site_id']} is not part of this incident")
        v = r.get("actual_restart_date")
        v = date.fromisoformat(v) if isinstance(v, str) and v else (v or None)
        if v and v < i.start_date:
            raise HTTPException(422, "a site cannot restart before the incident started")
        if v and v > S.today():
            raise HTTPException(422, "the actual restart cannot be in the future")
        if tgt.actual_restart_date != v:
            changes[str(r["site_id"])] = [S._iso(tgt.actual_restart_date), S._iso(v)]
            tgt.actual_restart_date = v
    return changes


def past_incidents(db: Session) -> list[dict]:
    out = []
    for i in db.scalars(select(Incident).order_by(Incident.start_date.desc(), Incident.id.desc())):
        n_sc = len(db.scalars(select(Scenario.id).where(Scenario.incident_id == i.id)).all())
        n_dec = len(db.scalars(select(Decision.id).where(Decision.incident_id == i.id)).all())
        out.append({"id": i.id, "title": i.title, "status": i.status, "start_date": i.start_date.isoformat(),
                    "site_code": i.site.code, "scenarios": n_sc, "decisions": n_dec,
                    "actual_restart_date": S._iso(i.actual_restart_date),
                    "expected_restart_date": S._iso(i.expected_restart_date)})
    return out
