"""Seeing the whole chain (Batch 6).

* downstream(): which finished products and customers a part shortage hits, and how much.
* exposure(): what a part at a plant carries every day (products, customers, revenue) and how
  many days the stock on hand covers.
* single_points(): parts whose supply hangs on one source, one supplier, one country, or one
  tier-2 company that every "independent" source shares.
* map_data() / region_impact(): plants, tier-1 sites and tier-2 companies with coordinates, and
  what an event inside a circle on the map touches, directly or through tier 2.

Rules (see README):
- A part shortage is shared between the products that use the part at that plant in proportion
  to their usage (build_per_day x qty_per). If any of those build rates is unknown, it is split
  evenly and flagged.
- A product short of two parts is short by the larger amount, not the sum.
- Finished units short = part units allocated / qty_per. Revenue at risk = finished units x price.
- Days of cover = usable stock / average daily demand over the next 28 days.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta
from typing import Callable, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (ApprovedSource, BomLine, DemandLine, Incident, Part, Plant, Product, Supplier, SupplierSite,
                     Tier2Link)
from . import services as S

COVER_WINDOW_DAYS = 28
USABLE_STATUSES = ("approved",)               # a source that can ship today
LISTED_STATUSES = ("approved", "conditional", "pending")  # still on the list, not disqualified


def _r(x: Optional[float], n: int = 2) -> Optional[float]:
    return None if x is None else round(x, n)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(a))


# --------------------------------------------------------------------------- products using a part

def users_of(db: Session, part_id: int, plant_id: int) -> list[dict]:
    """Products built at the plant that use the part, with their share of the part's usage."""
    lines = db.execute(select(BomLine, Product).join(Product, Product.id == BomLine.product_id)
                       .where(BomLine.part_id == part_id, Product.plant_id == plant_id)
                       .order_by(Product.code)).all()
    if not lines:
        return []
    known = all(p.build_per_day is not None for _, p in lines)
    usage = [(b.qty_per * p.build_per_day) if known else 1.0 for b, p in lines]
    total = sum(usage) or 1.0
    return [{"product_id": p.id, "code": p.code, "name": p.name, "customer": p.customer,
             "qty_per": b.qty_per, "build_per_day": p.build_per_day, "price_per_unit": p.price_per_unit,
             "margin_pct": p.margin_pct, "share": u / total, "share_basis": "usage" if known else "even"}
            for (b, p), u in zip(lines, usage)]


def downstream(db: Session, part_id: int, plant_id: int, units_short: float,
               first_short: Optional[date] = None) -> dict:
    """Finished products and customers hit by `units_short` units of this part missing at the plant."""
    users = users_of(db, part_id, plant_id)
    flags = []
    if not users:
        flags.append("No bill of materials links this part to a product at this plant: customer impact unknown.")
    elif users[0]["share_basis"] == "even":
        flags.append("A build rate is missing, so the shortage is split evenly between the products.")
    products = []
    for u in users:
        fin = units_short * u["share"] / u["qty_per"] if units_short else 0.0
        rev = fin * u["price_per_unit"] if u["price_per_unit"] is not None else None
        # margin at risk (Batch 15): what finance counts; None when the price or the margin is unknown
        mar = rev * u["margin_pct"] / 100 if rev is not None and u.get("margin_pct") is not None else None
        if units_short and u["price_per_unit"] is None:
            flags.append(f"{u['code']} has no price: its revenue at risk is unknown.")
        products.append({**{k: u[k] for k in ("product_id", "code", "name", "customer", "qty_per", "build_per_day",
                                               "price_per_unit")},
                         "share_pct": _r(u["share"] * 100, 1), "part_units_short": _r(units_short * u["share"]),
                         "finished_units_short": _r(fin), "revenue_at_risk": _r(rev),
                         "margin_pct": u.get("margin_pct"), "margin_at_risk": _r(mar),
                         "first_affected": first_short.isoformat() if first_short and units_short else None,
                         "short_of": [] if not units_short else [part_id]})
    return _summarise(products, flags)


def _summarise(products: list[dict], flags: list[str]) -> dict:
    cust: dict[str, dict] = {}
    for p in products:
        c = cust.setdefault(p["customer"] or "(no customer)", {"customer": p["customer"] or "(no customer)",
                                                                 "products": [], "finished_units_short": 0.0,
                                                                 "revenue_at_risk": 0.0, "revenue_unknown": False,
                                                                 "margin_at_risk": 0.0, "first_affected": None})
        c["products"].append(p["code"])
        c["finished_units_short"] += p["finished_units_short"] or 0
        if p["revenue_at_risk"] is None and p["finished_units_short"]:
            c["revenue_unknown"] = True
        c["revenue_at_risk"] += p["revenue_at_risk"] or 0
        c["margin_at_risk"] += p.get("margin_at_risk") or 0
        if p["first_affected"] and (c["first_affected"] is None or p["first_affected"] < c["first_affected"]):
            c["first_affected"] = p["first_affected"]
    customers = sorted(cust.values(), key=lambda c: (-c["revenue_at_risk"], c["customer"]))
    for c in customers:
        c["finished_units_short"], c["revenue_at_risk"] = _r(c["finished_units_short"]), _r(c["revenue_at_risk"])
        c["margin_at_risk"] = _r(c["margin_at_risk"])
    return {"products": products, "customers": customers,
            "finished_units_short": _r(sum(p["finished_units_short"] or 0 for p in products)),
            "revenue_at_risk": _r(sum(p["revenue_at_risk"] or 0 for p in products)),
            "margin_at_risk": _r(sum(p.get("margin_at_risk") or 0 for p in products)),
            "margin_unknown": any(p.get("margin_at_risk") is None and p["finished_units_short"] for p in products),
            "flags": list(dict.fromkeys(flags))}


def combine(results: Iterable[dict]) -> dict:
    """Several part shortages: a product is short by the LARGEST of its part-driven shortfalls."""
    by: dict[int, dict] = {}
    flags: list[str] = []
    for res in results:
        flags += res["flags"]
        for p in res["products"]:
            cur = by.get(p["product_id"])
            if cur is None:
                by[p["product_id"]] = dict(p, short_of=list(p["short_of"]))
                continue
            cur["short_of"] += p["short_of"]
            if (p["finished_units_short"] or 0) > (cur["finished_units_short"] or 0):
                for k in ("finished_units_short", "revenue_at_risk", "margin_at_risk", "part_units_short", "qty_per",
                          "share_pct"):
                    cur[k] = p.get(k)
            if p["first_affected"] and (cur["first_affected"] is None or p["first_affected"] < cur["first_affected"]):
                cur["first_affected"] = p["first_affected"]
    return _summarise(sorted(by.values(), key=lambda p: p["code"]), flags)


# --------------------------------------------------------------------------- what a part carries

def days_of_cover(db: Session, part_id: int, plant_id: int, t: date) -> dict:
    inv = S.latest_inventory(db, part_id, plant_id)
    rows = db.scalars(select(DemandLine.qty).where(
        DemandLine.part_id == part_id, DemandLine.plant_id == plant_id, DemandLine.demand_date >= t,
        DemandLine.demand_date < t + timedelta(days=COVER_WINDOW_DAYS))).all()
    per_day = sum(rows) / COVER_WINDOW_DAYS if rows else None
    usable = inv.usable_qty if inv else None
    if usable is not None:
        usable = max(usable - S.containment_held(db, part_id, plant_id, inv.as_of)[0], 0.0)
    cover = None if usable is None or not per_day else round(usable / per_day, 1)
    return {"usable_qty": usable, "demand_per_day": _r(per_day, 1), "days_of_cover": cover,
            "inventory_as_of": inv.as_of.isoformat() if inv else None}


def exposure(db: Session, part_id: int, plant_id: int, t: date) -> dict:
    users = users_of(db, part_id, plant_id)
    rev_day = sum((u["build_per_day"] or 0) * (u["price_per_unit"] or 0) for u in users)
    unknown = any(u["build_per_day"] is None or u["price_per_unit"] is None for u in users)
    return {"products": [{k: u[k] for k in ("product_id", "code", "name", "customer", "qty_per", "build_per_day",
                                            "price_per_unit")} for u in users],
            "customers": sorted({u["customer"] for u in users if u["customer"]}),
            "revenue_per_day": _r(rev_day), "revenue_per_day_unknown": unknown or not users,
            **days_of_cover(db, part_id, plant_id, t)}


# --------------------------------------------------------------------------- tier 2

def tier2_for_site(db: Session, site_id: int) -> list[Tier2Link]:
    return db.scalars(select(Tier2Link).where(Tier2Link.site_id == site_id).order_by(Tier2Link.tier2_code)).all()


def tier2_out(x: Tier2Link) -> dict:
    return {"id": x.id, "site_id": x.site_id, "site_code": x.site.code, "tier2_code": x.tier2_code,
            "tier2_name": x.tier2_name, "material": x.material, "part_id": x.part_id,
            "part_number": x.part.part_number if x.part else None, "city": x.city, "country": x.country,
            "lat": x.lat, "lon": x.lon, "share_pct": x.share_pct, "verified": x.verified}


def _tier2_feeding(links: list[Tier2Link], part_id: int) -> set[str]:
    """Tier-2 companies a site depends on for this part (site-wide links count for every part)."""
    return {x.tier2_code for x in links if x.part_id in (None, part_id)}


# --------------------------------------------------------------------------- single points of failure

def _mitigation(flags: list[dict]) -> Optional[str]:
    """The usual way out for each kind of single point (what a sourcing manager would try first)."""
    keys = {f["key"] for f in flags}
    if "sole_source" in keys:
        return ("Sole source: a second supplier is not an option. Hold strategic buffer stock, agree a long-term "
                "supply agreement with capacity and last-time-buy terms, and ask engineering about a design change.")
    if "no_ready_source" in keys:
        return "Finish approving a listed source; until then hold buffer stock."
    if "single_source" in keys:
        return "Single source by choice: qualify a second supplier (see Planning ahead, dual sourcing) or hold buffer."
    if "shared_tier2" in keys:
        return "Ask the suppliers to qualify a second tier-2 company, or approve a source that uses a different one."
    if "single_supplier" in keys:
        return "Approve a site from a different company."
    if "single_country" in keys:
        return "Approve a source in another country to spread tariff and regional risk."
    return None


def single_points(db: Session, t: date) -> dict:
    links_by_site: dict[int, list[Tier2Link]] = defaultdict(list)
    for x in db.scalars(select(Tier2Link)):
        links_by_site[x.site_id].append(x)
    names = {x.tier2_code: (x.tier2_name, x.city, x.country) for xs in links_by_site.values() for x in xs}
    pairs: dict[tuple[int, int], list[ApprovedSource]] = defaultdict(list)
    for s in db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(LISTED_STATUSES))):
        pairs[(s.part_id, s.plant_id)].append(s)
    rows = []
    for (part_id, plant_id), srcs in pairs.items():
        part, plant = db.get(Part, part_id), db.get(Plant, plant_id)
        # a supplier blocked by compliance screening cannot be bought from, approved or not (Batch 15)
        blocked = [s for s in srcs if s.site.supplier.compliance_status == "blocked"]
        ready = [s for s in srcs if s.approval_status in USABLE_STATUSES and s not in blocked]
        not_ready = [s for s in srcs if s.approval_status not in USABLE_STATUSES and s not in blocked]
        suppliers = {s.site.supplier_id for s in ready}
        countries = {s.site.country for s in ready if s.site.country}
        flags = []
        if not ready:
            flags.append({"key": "no_ready_source", "label": "No approved source",
                          "detail": "Every listed source is still conditional or pending."})
        elif len(ready) == 1 and part.sole_source:
            flags.append({"key": "sole_source", "label": "Sole source",
                          "detail": f"Only {ready[0].site.code} is approved, and no other supplier in the market can "
                                    "make this part."})
        elif len(ready) == 1:
            flags.append({"key": "single_source", "label": "Single source",
                          "detail": f"Only {ready[0].site.code} is approved"
                                    + (f"; {', '.join(s.site.code for s in not_ready)} not yet approved" if not_ready else "")
                                    + "."})
        else:
            if len(suppliers) == 1:
                flags.append({"key": "single_supplier", "label": "One supplier",
                              "detail": f"All {len(ready)} approved sites belong to {ready[0].site.supplier.name}."})
            if len(countries) == 1:
                flags.append({"key": "single_country", "label": "One country",
                              "detail": f"All approved sources are in {next(iter(countries))}."})
        tier2_sets = [_tier2_feeding(links_by_site.get(s.site_id, []), part_id) for s in ready]
        unknown_t2 = [s.site.code for s, t2 in zip(ready, tier2_sets) if not t2]
        shared = set.intersection(*tier2_sets) if len(ready) > 1 and all(tier2_sets) else set()
        def _named(codes):
            return ", ".join(f"{names[c][0]} ({names[c][1]}, {names[c][2]})" for c in sorted(codes))
        if shared:
            flags.append({"key": "shared_tier2", "label": "Shared tier-2",
                          "detail": f"Every approved source depends on {_named(shared)}: one event there stops them all."})
        elif len(ready) == 1 and not_ready:
            # the backup being qualified would not help if it relies on the same tier-2 company
            backup_sets = [_tier2_feeding(links_by_site.get(s.site_id, []), part_id) for s in not_ready]
            same = tier2_sets[0] & set.union(*backup_sets) if tier2_sets[0] and all(backup_sets) else set()
            if same:
                shared = same
                flags.append({"key": "shared_tier2", "label": "Shared tier-2",
                              "detail": f"The backup still in qualification depends on {_named(same)} too, "
                                        "so approving it would not remove this risk."})
        if blocked:
            flags.append({"key": "compliance_blocked", "label": "Blocked supplier",
                          "detail": f"{', '.join(s.site.code for s in blocked)} cannot be used: the supplier is blocked "
                                    "by compliance screening."})
        exp = exposure(db, part_id, plant_id, t)
        weight = {"no_ready_source": 4, "sole_source": 3, "single_source": 3, "shared_tier2": 3, "single_supplier": 2,
                  "single_country": 1, "compliance_blocked": 1}
        score = sum(weight[f["key"]] for f in flags)
        crit = part.criticality
        severity = ("high" if score >= 3 and crit == "A" else
                    "medium" if score >= 3 or (score and crit in ("A", "B")) else "low" if score else "none")
        rows.append({
            "part_id": part_id, "part_number": part.part_number, "description": part.description,
            "criticality": crit, "plant_id": plant_id, "plant_code": plant.code,
            "sources": [{"site_code": s.site.code, "supplier": s.site.supplier.name, "country": s.site.country,
                         "role": s.role, "approval_status": s.approval_status,
                         "tier2": sorted(_tier2_feeding(links_by_site.get(s.site_id, []), part_id))} for s in srcs],
            "approved_sources": len(ready), "suppliers": len(suppliers), "countries": sorted(countries),
            "shared_tier2": sorted(shared), "tier2_unknown_sites": unknown_t2,
            "flags": flags, "score": score, "severity": severity, "sole_source": part.sole_source,
            "mitigation": _mitigation(flags),
            "products": [p["code"] for p in exp["products"]], "customers": exp["customers"],
            "revenue_per_day": exp["revenue_per_day"], "days_of_cover": exp["days_of_cover"]})
    order = {"high": 0, "medium": 1, "low": 2, "none": 3}
    rows.sort(key=lambda r: (order[r["severity"]], -(r["revenue_per_day"] or 0), r["part_number"], r["plant_code"]))
    counts = defaultdict(int)
    for r in rows:
        for f in r["flags"]:
            counts[f["key"]] += 1
    return {"as_of": t.isoformat(), "items": rows, "counts": dict(counts),
            "at_risk": sum(1 for r in rows if r["flags"]),
            "revenue_per_day_exposed": _r(sum(r["revenue_per_day"] or 0 for r in rows if r["severity"] == "high"))}


# --------------------------------------------------------------------------- map and region events

def map_data(db: Session) -> dict:
    open_inc_sites = set()
    for i in db.scalars(select(Incident).where(Incident.status != "closed")):
        for x in S.incident_sites(db, i):
            open_inc_sites.add(x["site_id"])
    srcs = db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(LISTED_STATUSES))).all()
    lanes = defaultdict(lambda: {"parts": set(), "roles": set()})
    parts_by_site = defaultdict(set)
    for s in srcs:
        k = (s.site_id, s.plant_id)
        lanes[k]["parts"].add(s.part.part_number)
        lanes[k]["roles"].add(s.role)
        parts_by_site[s.site_id].add(s.part.part_number)
    plants = [{"id": p.id, "code": p.code, "name": p.name, "city": p.city, "country": p.country, "lat": p.lat,
               "lon": p.lon} for p in db.scalars(select(Plant).order_by(Plant.code))]
    sites = [{"id": s.id, "code": s.code, "name": s.name, "supplier": s.supplier.name, "supplier_id": s.supplier_id,
              "city": s.city, "country": s.country, "lat": s.lat, "lon": s.lon, "status": s.supplier.status,
              "parts": sorted(parts_by_site.get(s.id, ())), "incident": s.id in open_inc_sites}
             for s in db.scalars(select(SupplierSite).order_by(SupplierSite.code))]
    t2: dict[str, dict] = {}
    t2_links = []
    for x in db.scalars(select(Tier2Link).order_by(Tier2Link.tier2_code)):
        n = t2.setdefault(x.tier2_code, {"code": x.tier2_code, "name": x.tier2_name, "city": x.city,
                                         "country": x.country, "lat": x.lat, "lon": x.lon, "materials": set(),
                                         "feeds": set()})
        n["materials"].add(x.material)
        n["feeds"].add(x.site.code)
        t2_links.append({"tier2_code": x.tier2_code, "site_id": x.site_id, "material": x.material,
                         "part_number": x.part.part_number if x.part else None})
    tier2 = [{**n, "materials": sorted(n["materials"]), "feeds": sorted(n["feeds"])} for n in t2.values()]
    missing = [s["code"] for s in sites if s["lat"] is None] + [p["code"] for p in plants if p["lat"] is None] + \
        [n["code"] for n in tier2 if n["lat"] is None]
    return {"plants": plants, "sites": sites, "tier2": tier2,
            "lanes": [{"site_id": k[0], "plant_id": k[1], "parts": sorted(v["parts"]),
                       "role": "primary" if "primary" in v["roles"] else "alternate"} for k, v in lanes.items()],
            "tier2_links": t2_links, "missing_location": missing}


def region_impact(db: Session, lat: float, lon: float, radius_km: float, outage_days: int, t: date) -> dict:
    """What an event inside the circle touches (see area_impact)."""
    def inside(o) -> bool:
        return o.lat is not None and o.lon is not None and haversine_km(lat, lon, o.lat, o.lon) <= radius_km

    return {"center": {"lat": lat, "lon": lon}, "radius_km": radius_km, **area_impact(db, inside, outage_days, t)}


def country_impact(db: Session, country: str, outage_days: int, t: date) -> dict:
    """The same for a whole country (sites, plants and tier-2 companies whose country matches)."""
    c = country.strip().lower()
    return area_impact(db, lambda o: (o.country or "").strip().lower() == c, outage_days, t)


def area_impact(db: Session, inside: Callable[[object], bool], outage_days: int, t: date) -> dict:
    """What an event over an area touches. `inside(x)` says whether a site, plant or tier-2 link is in
    it. Sources at a hit site, or at a site that depends on a hit tier-2 company for the part, are
    treated as down for `outage_days`. A part/plant still covered by an approved source outside the
    event is listed but not counted as a loss."""
    sites = db.scalars(select(SupplierSite)).all()
    plants = db.scalars(select(Plant)).all()
    links = db.scalars(select(Tier2Link)).all()
    hit_sites = {s.id: s for s in sites if inside(s)}
    hit_plants = {p.id: p for p in plants if inside(p)}
    hit_t2 = {x.tier2_code for x in links if inside(x)}
    # indirect: (site, part or None) that lose a tier-2 input
    via_t2: dict[int, list[Tier2Link]] = defaultdict(list)
    for x in links:
        if x.tier2_code in hit_t2:
            via_t2[x.site_id].append(x)

    def why_down(s: ApprovedSource) -> Optional[str]:
        if s.site_id in hit_sites:
            return f"{s.site.code} is inside the area"
        ins = [x for x in via_t2.get(s.site_id, []) if x.part_id in (None, s.part_id)]
        if ins:
            return f"{s.site.code} gets {ins[0].material} from {ins[0].tier2_name} ({ins[0].city}), inside the area"
        return None

    pairs: dict[tuple[int, int], list[ApprovedSource]] = defaultdict(list)
    for s in db.scalars(select(ApprovedSource).where(ApprovedSource.approval_status.in_(LISTED_STATUSES))):
        pairs[(s.part_id, s.plant_id)].append(s)
    affected, losses = [], []
    for (part_id, plant_id), srcs in pairs.items():
        down = {s.id: why_down(s) for s in srcs}
        if not any(down.values()):
            continue
        part, plant = db.get(Part, part_id), db.get(Plant, plant_id)
        ready_up = [s for s in srcs if s.approval_status in USABLE_STATUSES and not down[s.id]]
        cover = days_of_cover(db, part_id, plant_id, t)
        covered = bool(ready_up)
        gap_days = 0.0
        if not covered:
            gap_days = outage_days if cover["days_of_cover"] is None else max(0.0, outage_days - cover["days_of_cover"])
        units_short = gap_days * (cover["demand_per_day"] or 0)
        ds = downstream(db, part_id, plant_id, 0 if covered else units_short,
                        t + timedelta(days=math.floor(cover["days_of_cover"] or 0)) if not covered and units_short else None)
        affected.append({"part_id": part_id, "part_number": part.part_number, "description": part.description,
                         "criticality": part.criticality, "plant_id": plant_id, "plant_code": plant.code,
                         "hit_sources": [{"site_code": s.site.code, "role": s.role, "why": down[s.id]}
                                         for s in srcs if down[s.id]],
                         "covered_by": [s.site.code for s in ready_up], "covered": covered,
                         **cover, "gap_days": _r(gap_days, 1), "part_units_short": _r(units_short),
                         "products": [p["code"] for p in ds["products"]]})
        if not covered:
            losses.append(ds)
    for p in hit_plants.values():  # an own plant inside the area: everything it builds stops
        for prod in db.scalars(select(Product).where(Product.plant_id == p.id)):
            fin = outage_days * (prod.build_per_day or 0)
            losses.append(_summarise([{"product_id": prod.id, "code": prod.code, "name": prod.name,
                                       "customer": prod.customer, "qty_per": None, "build_per_day": prod.build_per_day,
                                       "price_per_unit": prod.price_per_unit, "share_pct": None,
                                       "part_units_short": None, "finished_units_short": _r(fin),
                                       "revenue_at_risk": _r(fin * prod.price_per_unit) if prod.price_per_unit is not None else None,
                                       "first_affected": t.isoformat(), "short_of": []}],
                                     [f"Plant {p.code} is inside the area: its own output stops."]))
    order = {"A": 0, "B": 1, "C": 2}
    affected.sort(key=lambda a: (a["covered"], order.get(a["criticality"], 3), a["part_number"], a["plant_code"]))
    total = combine(losses)
    return {"outage_days": outage_days,
            "sites": [{"id": s.id, "code": s.code, "supplier": s.supplier.name, "city": s.city} for s in hit_sites.values()],
            "plants": [{"id": p.id, "code": p.code, "name": p.name} for p in hit_plants.values()],
            "tier2": [{"code": c, "name": n, "city": ci} for c, n, ci in
                      sorted({(x.tier2_code, x.tier2_name, x.city) for x in links if x.tier2_code in hit_t2})],
            "indirect_sites": sorted({x.site.code for xs in via_t2.values() for x in xs} - {s.code for s in hit_sites.values()}),
            "affected": affected, "impact": total,
            "basis": f"Sources inside the area, or relying on a tier-2 company inside it, are down for {outage_days} days. "
                     "A part with an approved source outside the area is treated as covered. Otherwise it runs short "
                     "once its stock runs out: (outage days - days of cover) x daily demand."}


def incident_customer_impact(db: Session, incident: Incident, horizon: int = 28) -> dict:
    """'Do nothing' outage projection for every affected part/plant -> products and customers."""
    impact = S.incident_impact(db, incident)
    results, rows = [], []
    for a in impact["affected"]:
        frozen = S.freeze_outage_scenario(db, incident, a["part_id"], a["plant_id"], {"horizon_days": horizon})
        out = S.compute_outage_scenario(frozen)["outage"]
        first = date.fromisoformat(out["first_shortage_date"]) if out["first_shortage_date"] else None
        # peak, not ending, backlog: a late receipt can clear the backlog by the horizon end
        # after customers have already missed builds
        short = out.get("peak_backlog", out["ending_backlog"])
        ds = downstream(db, a["part_id"], a["plant_id"], short, first)
        results.append(ds)
        rows.append({"part_number": a["part_number"], "plant_code": a["plant_code"],
                     "first_shortage_date": out["first_shortage_date"], "ending_backlog": out["ending_backlog"], "peak_backlog": short,
                     "products": [p["code"] for p in ds["products"]]})
    return {"horizon_days": horizon, "parts": rows, **combine(results),
            "basis": f"If nothing is done: the outage projection over {horizon} days for each affected part, "
                     "with no alternate, transfer or expedite. Units short is the largest backlog at any point."}
