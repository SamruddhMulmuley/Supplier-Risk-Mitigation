"""Outside risk signals (Batch 8): what happens outside the company that could hit supply.

All four come in as files from outside feeds (news/weather alert services, credit agencies, country
risk providers, market data), imported through the normal import screen, so every reading is dated,
attributed to a source and kept. Nothing here calls the internet.

Alerts          An event located by a circle or a country. Its exposure is worked out with the same
                rules as the map's region event (chain.area_impact): tier-1 sites inside, sites hit
                through a tier-2 company inside, parts that run short after their days of cover, and
                the customers and revenue behind them. Triage: new -> reviewed | dismissed | incident
                (opens a supplier-outage incident for every affected site).
Financial       Latest credit reading per supplier, compared with the one before. Flags: bankruptcy
                filing or going-concern warning (high), default probability >= 5% (high) or >= 2%
                (medium), rating CCC+ or worse (high) or B- or worse (medium), down 2+ notches (medium).
Country         Latest reading per country, with what is sourced from there: sites, tier-2 companies,
                part/plant pairs (and those with no approved source elsewhere), an annual spend
                estimate and the tariff cost on it. Sanctions are always high.
Commodities     Price change over 30 and 90 days, and what it does to each part that contains the
                commodity: qty per unit x price change x pass-through, per unit and per day of demand.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import chain as CH, services as S
from .importer import RATINGS
from .models import (Plant, ApprovedSource, CommodityPrice, CountryRisk, DemandLine, Incident, IncidentSite, Part,
                     PartCommodity, ReceiptRecord, RiskAlert, Supplier, SupplierFinancial, SupplierSite, Tier2Link,
                     User, utcnow)

PD_HIGH, PD_WATCH = 5.0, 2.0
RATING_HIGH, RATING_WATCH = RATINGS.index("CCC+"), RATINGS.index("B-")
DOWNGRADE_NOTCHES = 2
COUNTRY_HIGH = 4
SPEND_WINDOW_DAYS = 90
COMMODITY_HIGH_PCT, COMMODITY_WATCH_PCT = 15.0, 8.0
LEVELS = {"none": 0, "low": 1, "medium": 2, "high": 3}
SEV_RANK = {"high": 0, "medium": 1, "low": 2}
USABLE = CH.USABLE_STATUSES  # same rule as the map: only an approved source can ship today


def _r(x: Optional[float], n: int = 2) -> Optional[float]:
    return None if x is None else round(x, n)


def _iso(d) -> Optional[str]:
    return d.isoformat() if d else None


def _worst(*levels: str) -> str:
    return max(levels, key=lambda x: LEVELS[x], default="none")


# =========================================================================== alerts

def alert_exposure(db: Session, a: RiskAlert, t: date) -> dict:
    if a.lat is not None and a.lon is not None and a.radius_km:
        imp = CH.region_impact(db, a.lat, a.lon, a.radius_km, a.expected_days, t)
        near = min(((CH.haversine_km(a.lat, a.lon, s.lat, s.lon), s.code) for s in db.scalars(select(SupplierSite))
                    if s.lat is not None and s.lon is not None), default=None)
        where = f"within {a.radius_km:g} km"
    else:
        imp = CH.country_impact(db, a.country, a.expected_days, t)
        near, where = None, f"in {a.country}"
    short = [x for x in imp["affected"] if not x["covered"] and (x["part_units_short"] or 0) > 0]
    relevance = ("direct" if imp["sites"] or imp["plants"] else "tier2" if imp["indirect_sites"] else "none")
    return {**imp, "where": where, "relevance": relevance,
            "nearest_site": {"code": near[1], "km": round(near[0])} if near else None,
            "parts_short": len(short), "parts_touched": len(imp["affected"])}


def alert_out(a: RiskAlert, ex: Optional[dict] = None) -> dict:
    out = {"id": a.id, "ref": a.ref, "kind": a.kind, "title": a.title, "source": a.source, "url": a.url,
           "lat": a.lat, "lon": a.lon, "radius_km": a.radius_km, "country": a.country, "severity": a.severity,
           "starts_on": a.starts_on.isoformat(), "expected_days": a.expected_days,
           "ends_on": (a.starts_on + timedelta(days=a.expected_days)).isoformat(),
           "received_at": a.received_at.isoformat(timespec="seconds"), "status": a.status,
           "reviewed_by": a.reviewed_by, "reviewed_at": a.reviewed_at.isoformat(timespec="seconds") if a.reviewed_at else None,
           "note": a.note, "incident_id": a.incident_id}
    if ex is not None:
        out["exposure"] = {"relevance": ex["relevance"], "where": ex["where"],
                           "sites": [s["code"] for s in ex["sites"]], "indirect_sites": ex["indirect_sites"],
                           "tier2": [x["name"] for x in ex["tier2"]], "plants": [p["code"] for p in ex["plants"]],
                           "parts_touched": ex["parts_touched"], "parts_short": ex["parts_short"],
                           "finished_units_short": ex["impact"]["finished_units_short"],
                           "revenue_at_risk": ex["impact"]["revenue_at_risk"],
                           "customers": [c["customer"] for c in ex["impact"]["customers"] if c["finished_units_short"]],
                           "nearest_site": ex["nearest_site"]}
    return out


def list_alerts(db: Session, status: str, t: date) -> list[dict]:
    q = select(RiskAlert)
    if status == "active":
        q = q.where(RiskAlert.status.in_(("new", "reviewed")))
    elif status != "all":
        q = q.where(RiskAlert.status == status)
    rows = [alert_out(a, alert_exposure(db, a, t)) for a in db.scalars(q)]
    rel = {"direct": 0, "tier2": 1, "none": 2}
    rows.sort(key=lambda x: (x["status"] != "new", rel[x["exposure"]["relevance"]], SEV_RANK.get(x["severity"], 3),
                             -(x["exposure"]["revenue_at_risk"] or 0), x["starts_on"]))
    return rows


def triage(db: Session, a: RiskAlert, user: User, verb: str, note: str) -> None:
    note = (note or "").strip()
    if a.status == "incident":
        raise HTTPException(409, "this alert already opened an incident")
    if verb == "dismiss" and len(note) < 5:
        raise HTTPException(422, "say why it is dismissed (at least 5 characters)")
    if verb not in ("review", "dismiss", "reopen"):
        raise HTTPException(404, "unknown action")
    a.status = {"review": "reviewed", "dismiss": "dismissed", "reopen": "new"}[verb]
    a.reviewed_by, a.reviewed_at, a.note = (None, None, a.note) if verb == "reopen" else (user.username, utcnow(), note)
    S.audit(db, user.username, verb, "alert", a.ref, {"note": note})


def alert_to_incident(db: Session, a: RiskAlert, user: User, t: date) -> Incident:
    if a.status == "incident":
        raise HTTPException(409, "this alert already opened an incident")
    ex = alert_exposure(db, a, t)
    codes = [s["code"] for s in ex["sites"]] + [c for c in ex["indirect_sites"] if c not in {s["code"] for s in ex["sites"]}]
    if not codes:
        raise HTTPException(422, "no supplier site is affected, so there is no supplier outage to record")
    sites = {s.code: s for s in db.scalars(select(SupplierSite).where(SupplierSite.code.in_(codes)))}
    start = max(a.starts_on, t)
    restart = a.starts_on + timedelta(days=a.expected_days)
    via = [c for c in ex["indirect_sites"] if c in codes]
    notes = (f"Opened from outside alert {a.ref} ({a.source or 'feed'}): {a.title}. "
             + (f"Hit through tier 2 ({', '.join(x['name'] for x in ex['tier2'])}): {', '.join(via)}. " if via else "")
             + "Restart dates are the alert's expected duration: confirm with each supplier.")
    first = sites[codes[0]]
    i = Incident(site_id=first.id, incident_type="site_outage", title=a.title[:200], start_date=start,
                 expected_restart_date=max(restart, start), restart_to_ship_days=2, notes=notes,
                 created_by=user.username, status="open")
    i.extra_sites = [IncidentSite(site_id=sites[c].id, expected_restart_date=max(restart, start), restart_to_ship_days=2,
                                  capacity_pct=0) for c in codes[1:]]
    db.add(i)
    db.flush()
    a.status, a.incident_id, a.reviewed_by, a.reviewed_at = "incident", i.id, user.username, utcnow()
    S.audit(db, user.username, "create", "incident", i.id, {"from_alert": a.ref, "sites": codes})
    S.audit(db, user.username, "incident", "alert", a.ref, {"incident_id": i.id, "sites": codes})
    return i


# =========================================================================== financial health

def _rating_idx(r: Optional[str]) -> Optional[int]:
    return RATINGS.index(r) if r in RATINGS else None


def financial_flags(latest: SupplierFinancial, prev: Optional[SupplierFinancial]) -> list[dict]:
    f = []
    if latest.bankruptcy_filing:
        f.append({"key": "bankruptcy", "level": "high", "label": "Bankruptcy filing"})
    if latest.going_concern:
        f.append({"key": "going_concern", "level": "high", "label": "Going-concern warning"})
    pd = latest.default_prob_pct
    if pd is not None and pd >= PD_WATCH:
        f.append({"key": "default_prob", "level": "high" if pd >= PD_HIGH else "medium",
                  "label": f"Default probability {pd:g}%"})
    ri = _rating_idx(latest.rating)
    if ri is not None and ri >= RATING_WATCH:
        f.append({"key": "rating", "level": "high" if ri >= RATING_HIGH else "medium",
                  "label": f"Rating {latest.rating}"})
    if prev is not None and ri is not None and _rating_idx(prev.rating) is not None:
        notches = ri - _rating_idx(prev.rating)
        if notches >= DOWNGRADE_NOTCHES:
            f.append({"key": "downgrade", "level": "medium",
                      "label": f"Down {notches} notches ({prev.rating} → {latest.rating})"})
    return f


def _fin_out(x: SupplierFinancial) -> dict:
    return {"as_of": x.as_of.isoformat(), "source": x.source, "rating": x.rating, "default_prob_pct": x.default_prob_pct,
            "bankruptcy_filing": x.bankruptcy_filing, "going_concern": x.going_concern, "notes": x.notes}


def supplier_financial(db: Session, supplier_id: int) -> dict:
    rows = db.scalars(select(SupplierFinancial).where(SupplierFinancial.supplier_id == supplier_id)
                      .order_by(SupplierFinancial.as_of.desc(), SupplierFinancial.id.desc())).all()
    if not rows:
        return {"latest": None, "previous": None, "flags": [], "level": "unknown", "history": []}
    latest, prev = rows[0], (rows[1] if len(rows) > 1 else None)
    flags = financial_flags(latest, prev)
    return {"latest": _fin_out(latest), "latest_id": latest.id, "previous": _fin_out(prev) if prev else None,
            "flags": flags, "level": _worst(*(x["level"] for x in flags)) if flags else "none",
            "history": [_fin_out(x) for x in rows]}


def _supplier_exposure(db: Session, supplier_id: int, t: date) -> dict:
    """Parts the supplier supplies, those with no other approved source, and the revenue per day they carry."""
    srcs = db.scalars(select(ApprovedSource).join(SupplierSite).where(SupplierSite.supplier_id == supplier_id,
                                                                      ApprovedSource.approval_status.in_(USABLE))).all()
    pairs = sorted({(s.part_id, s.plant_id) for s in srcs})
    sole, rev = [], 0.0
    for part_id, plant_id in pairs:
        others = db.scalars(select(ApprovedSource).join(SupplierSite).where(
            ApprovedSource.part_id == part_id, ApprovedSource.plant_id == plant_id,
            ApprovedSource.approval_status.in_(USABLE), SupplierSite.supplier_id != supplier_id)).first()
        label = f"{db.get(Part, part_id).part_number}@{_plant_code(db, plant_id)}"
        if others is None:
            sole.append(label)
            rev += CH.exposure(db, part_id, plant_id, t)["revenue_per_day"] or 0
    return {"parts": len(pairs), "sole_source": sole, "sole_revenue_per_day": _r(rev)}


def financial_watch(db: Session, t: date) -> list[dict]:
    out = []
    for sup in db.scalars(select(Supplier).order_by(Supplier.name)):
        f = supplier_financial(db, sup.id)
        out.append({"supplier_id": sup.id, "supplier": sup.name, "country": sup.country, "owner": sup.owner,
                    **{k: f[k] for k in ("latest", "previous", "flags", "level")},
                    **_supplier_exposure(db, sup.id, t)})
    out.sort(key=lambda x: (-LEVELS.get(x["level"], 0), -(x["sole_revenue_per_day"] or 0), x["supplier"]))
    return out


# =========================================================================== country risk

def _latest_countries(db: Session) -> dict[str, tuple[CountryRisk, Optional[CountryRisk]]]:
    by: dict[str, list[CountryRisk]] = defaultdict(list)
    for x in db.scalars(select(CountryRisk).order_by(CountryRisk.as_of.desc(), CountryRisk.id.desc())):
        by[x.country.strip().upper()].append(x)
    return {k: (v[0], v[1] if len(v) > 1 else None) for k, v in by.items()}


def _country_level(x: Optional[CountryRisk]) -> str:
    if x is None:
        return "unknown"
    if x.sanctions or x.overall >= COUNTRY_HIGH:
        return "high"
    return "medium" if x.overall == 3 or (x.tariff_pct or 0) > 0 else "low"


def country_watch(db: Session, t: date) -> list[dict]:
    latest = _latest_countries(db)
    sites = db.scalars(select(SupplierSite)).all()
    links = db.scalars(select(Tier2Link)).all()
    srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(USABLE))).all()
    price = {(s.site_id, s.part_id, s.plant_id): s.unit_price for s in srcs}
    since = t - timedelta(days=SPEND_WINDOW_DAYS)
    receipts = db.scalars(select(ReceiptRecord).where(ReceiptRecord.received_date > since,
                                                      ReceiptRecord.received_date <= t)).all()
    countries = sorted({(s.country or "").upper() for s in sites if s.country} | {(x.country or "").upper() for x in links
                                                                                 if x.country} | set(latest))
    out = []
    for c in countries:
        cur, prev = latest.get(c, (None, None))
        here = [s for s in sites if (s.country or "").upper() == c]
        ids = {s.id for s in here}
        pairs: dict[tuple[int, int], list[ApprovedSource]] = defaultdict(list)
        for s in srcs:
            pairs[(s.part_id, s.plant_id)].append(s)
        from_here = sorted({k for k, v in pairs.items() if any(s.site_id in ids for s in v)})
        only_here = [k for k in from_here if all(s.site_id in ids for s in pairs[k])]
        spend, priced = 0.0, True
        for r in receipts:
            if r.site_id in ids:
                p = price.get((r.site_id, r.part_id, r.plant_id))
                if p is None:
                    priced = False
                else:
                    spend += r.qty * p
        spend_year = spend * 365 / SPEND_WINDOW_DAYS
        tariff = cur.tariff_pct if cur else None
        label = lambda k: f"{db.get(Part, k[0]).part_number}@{_plant_code(db, k[1])}"  # noqa: E731
        out.append({"country": c, "level": _country_level(cur),
                    "reading": {"as_of": cur.as_of.isoformat(), "overall": cur.overall, "political": cur.political,
                                "tariff_pct": cur.tariff_pct, "sanctions": cur.sanctions, "notes": cur.notes} if cur else None,
                    "change": None if not (cur and prev) else {
                        "overall": cur.overall - prev.overall,
                        "tariff_pct": _r((cur.tariff_pct or 0) - (prev.tariff_pct or 0), 1), "since": prev.as_of.isoformat()},
                    "sites": [s.code for s in here], "suppliers": sorted({s.supplier.name for s in here}),
                    "tier2": sorted({x.tier2_name for x in links if (x.country or "").upper() == c}),
                    "parts": [label(k) for k in from_here], "only_from_here": [label(k) for k in only_here],
                    "spend_per_year": _r(spend_year, 0) if ids else None, "spend_complete": priced,
                    "tariff_cost_per_year": _r(spend_year * tariff / 100, 0) if tariff and ids else (0 if ids else None)})
    out.sort(key=lambda x: (-LEVELS.get(x["level"], 0) if x["level"] != "unknown" else -1.5,
                            -(len(x["only_from_here"])), x["country"]))
    return out


def _plant_code(db, plant_id):
    return db.get(Plant, plant_id).code


# =========================================================================== commodities

def _price_on(series: list[CommodityPrice], d: date) -> Optional[CommodityPrice]:
    best = None
    for x in series:
        if x.as_of <= d:
            best = x
    return best


def commodity_trends(db: Session, t: date) -> dict[str, dict]:
    by: dict[str, list[CommodityPrice]] = defaultdict(list)
    for x in db.scalars(select(CommodityPrice).where(CommodityPrice.as_of <= t).order_by(CommodityPrice.as_of)):
        by[x.commodity].append(x)
    out = {}
    for name, series in by.items():
        last = series[-1]

        def chg(days):
            base = _price_on(series, last.as_of - timedelta(days=days))
            return (None, None) if base is None else (base, _r((last.price - base.price) / base.price * 100, 1))

        b30, c30 = chg(30)
        b90, c90 = chg(90)
        level = ("high" if c90 is not None and c90 >= COMMODITY_HIGH_PCT else
                 "medium" if c90 is not None and c90 >= COMMODITY_WATCH_PCT else "low")
        out[name] = {"commodity": name, "unit": last.unit, "latest": last.price, "as_of": last.as_of.isoformat(),
                     "change_30d_pct": c30, "change_90d_pct": c90, "price_90d_ago": b90.price if b90 else None,
                     "level": level, "series": [{"as_of": x.as_of.isoformat(), "price": x.price} for x in series[-26:]]}
    return out


def _demand_per_day(db: Session, part_id: int, t: date) -> Optional[float]:
    rows = db.scalars(select(DemandLine.qty).where(DemandLine.part_id == part_id, DemandLine.demand_date >= t,
                                                   DemandLine.demand_date < t + timedelta(days=CH.COVER_WINDOW_DAYS))).all()
    return sum(rows) / CH.COVER_WINDOW_DAYS if rows else None


def part_commodity_exposure(db: Session, t: date, part_id: Optional[int] = None,
                            trends: Optional[dict] = None) -> list[dict]:
    trends = trends if trends is not None else commodity_trends(db, t)
    q = select(PartCommodity, Part).join(Part)
    if part_id is not None:
        q = q.where(PartCommodity.part_id == part_id)
    out = []
    for pc, part in db.execute(q.order_by(Part.part_number, PartCommodity.commodity)):
        tr = trends.get(pc.commodity)
        delta = None if not tr or tr["price_90d_ago"] is None else tr["latest"] - tr["price_90d_ago"]
        per_unit = None if delta is None else pc.qty_per_unit * delta * pc.passthrough_pct / 100
        dpd = _demand_per_day(db, part.id, t)
        out.append({"part_id": part.id, "part_number": part.part_number, "description": part.description,
                    "commodity": pc.commodity, "qty_per_unit": pc.qty_per_unit, "unit": tr["unit"] if tr else "",
                    "passthrough_pct": pc.passthrough_pct, "change_90d_pct": tr["change_90d_pct"] if tr else None,
                    "cost_change_per_unit": _r(per_unit, 4), "unit_cost": part.unit_cost or None,
                    "pct_of_unit_cost": _r(per_unit / part.unit_cost * 100, 1) if per_unit is not None and part.unit_cost else None,
                    "demand_per_day": _r(dpd, 1),
                    "cost_change_per_day": _r(per_unit * dpd) if per_unit is not None and dpd else None,
                    "level": tr["level"] if tr else "unknown"})
    out.sort(key=lambda x: -(x["cost_change_per_day"] or 0))
    return out


# =========================================================================== overview and actions

def overview(db: Session, t: date) -> dict:
    alerts = list_alerts(db, "active", t)
    fin = financial_watch(db, t)
    countries = country_watch(db, t)
    trends = commodity_trends(db, t)
    parts = part_commodity_exposure(db, t, trends=trends)
    return {"as_of": t.isoformat(),
            "counts": {"alerts_new": sum(1 for a in alerts if a["status"] == "new"),
                       "alerts_exposed": sum(1 for a in alerts if a["exposure"]["relevance"] != "none"),
                       "financial_high": sum(1 for f in fin if f["level"] == "high"),
                       "financial_medium": sum(1 for f in fin if f["level"] == "medium"),
                       "countries_high": sum(1 for c in countries if c["level"] == "high"),
                       "commodities_up": sum(1 for c in trends.values() if c["level"] in ("high", "medium"))},
            "alerts": alerts, "financial": fin, "countries": countries,
            "commodities": sorted(trends.values(), key=lambda c: -(c["change_90d_pct"] or 0)),
            "part_commodities": parts,
            "commodity_cost_per_day": _r(sum(p["cost_change_per_day"] or 0 for p in parts)),
            "freshness": {e: _fresh(db, e) for e in ("alerts", "financials", "country_risk", "commodity_prices")}}


def _fresh(db: Session, entity: str) -> Optional[str]:
    from sqlalchemy import func
    from .models import ImportBatch
    x = db.scalar(select(func.max(ImportBatch.committed_at)).where(ImportBatch.entity == entity,
                                                                   ImportBatch.status == "committed"))
    return x.isoformat(timespec="seconds") if x else None


def wanted_actions(db: Session, t: date) -> dict[str, dict]:
    """System actions for evaluation.sync_actions: a supplier whose financial health is high risk, and
    each supplier with a site in a sanctioned country. Keyed by the reading, so a new reading that
    is still bad opens a fresh action and closes the old one."""
    wanted = {}
    for sup in db.scalars(select(Supplier)):
        f = supplier_financial(db, sup.id)
        if f["level"] == "high":
            why = "; ".join(x["label"] for x in f["flags"] if x["level"] == "high")
            wanted[f"fin:{sup.id}:{f['latest_id']}"] = dict(
                source="financial", supplier_id=sup.id, site_id=None,
                title=f"Review financial health of {sup.name} ({why}): plan supply protection",
                owner=sup.owner or "unassigned", due_date=t + timedelta(days=7))
    latest = _latest_countries(db)
    for site in db.scalars(select(SupplierSite)):
        cur = latest.get((site.country or "").upper(), (None, None))[0]
        if cur is not None and cur.sanctions:
            wanted[f"sanction:{site.supplier_id}:{cur.id}"] = dict(
                source="country", supplier_id=site.supplier_id, site_id=site.id,
                title=f"Sanctions affecting {site.country}: confirm {site.supplier.name} can still ship ({site.code})",
                owner=site.supplier.owner or "unassigned", due_date=t + timedelta(days=3))
    return wanted
