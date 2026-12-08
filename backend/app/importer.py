"""CSV import: preview with row-level errors and unresolved mappings, then commit
valid rows. Every entity has a natural key, so re-importing the same file
updates or leaves rows unchanged and never duplicates them."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, time
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (utcnow, CommodityPrice, CountryRisk, PartCommodity, RiskAlert, SupplierFinancial, BomLine, Product, Tier2Link, ApprovedSource, CapacityPool, DemandHistory, DemandLine, InventoryLot, SiteClosure, ImportBatch, InventorySnapshot, Part, Plant,
                     POCommitHistory, POLine, QualificationEvidence, ReceiptRecord, Supplier, SupplierSite)

# column spec: name -> (type, required)
TEMPLATES: dict[str, dict[str, tuple[str, bool]]] = {
    "suppliers": {"supplier_code": ("str", True), "name": ("str", True), "country": ("str", False),
                  "owner": ("str", False), "compliance_status": ("enum:clear|review|blocked", False),
                  "compliance_screened_on": ("date", False), "compliance_notes": ("str", False)},
    "sites": {"site_code": ("str", True), "supplier_code": ("ref:supplier", True), "name": ("str", True),
              "city": ("str", False), "country": ("str", False), "lat": ("lat", False), "lon": ("lon", False)},
    "parts": {"part_number": ("str", True), "description": ("str", True), "uom": ("str", True),
              "criticality": ("enum:A|B|C", True), "current_revision": ("str", True), "unit_cost": ("float", False),
              "shortage_cost_per_unit_day": ("float", False), "sole_source": ("bool", False)},
    "plants": {"plant_code": ("str", True), "name": ("str", True), "receipt_cutoff": ("time", False),
               "inspection_days": ("int", False), "city": ("str", False), "country": ("str", False),
               "lat": ("lat", False), "lon": ("lon", False)},
    "capacity_pools": {"pool_code": ("str", True), "site_code": ("ref:site", True), "part_number": ("ref:part", True),
                       "capacity_units": ("float", False), "period_days": ("int", False),
                       "allocation_known": ("bool", False), "verified": ("bool", False)},
    "approved_sources": {
        "part_number": ("ref:part", True), "plant_code": ("ref:plant", True), "site_code": ("ref:site", True),
        "role": ("enum:primary|alternate", True),
        "approval_status": ("enum:approved|conditional|pending|disqualified", True),
        "approved_revision": ("str", False), "unit_price": ("float", False), "premium_per_unit": ("float", False),
        "activation_days": ("int", False), "production_days": ("int", False), "transit_days": ("int", False),
        "tooling_status": ("enum:ready|not_ready|unknown", False), "tooling_lead_days": ("int", False),
        "capacity_pool_code": ("ref:pool", False), "freight_cost": ("float", False), "buyer": ("str", False),
        "min_order_qty": ("float", False), "order_multiple": ("float", False)},
    "inventory": {"part_number": ("ref:part", True), "plant_code": ("ref:plant", True), "as_of": ("date", True),
                  "usable_qty": ("float", True), "quarantined_qty": ("float", False)},
    "demand": {"part_number": ("ref:part", True), "plant_code": ("ref:plant", True),
               "demand_date": ("date", True), "qty": ("float", True), "firm_qty": ("float", False)},
    "po_lines": {"po_number": ("str", True), "line_number": ("int", True), "part_number": ("ref:part", True),
                 "plant_code": ("ref:plant", True), "site_code": ("ref:site", True), "qty": ("float", True),
                 "uom": ("str", False), "order_date": ("date", False), "commit_date": ("date", False),
                 "arrival_time": ("time", False), "confirmed": ("bool", False), "in_transit": ("bool", False),
                 "status": ("enum:open|received|cancelled", False), "buyer": ("str", False)},
    "receipts": {"receipt_number": ("str", True), "po_number": ("str", False), "part_number": ("ref:part", True),
                 "plant_code": ("ref:plant", True), "site_code": ("ref:site", True), "order_date": ("date", False),
                 "commit_date": ("date", False), "received_date": ("date", True), "qty": ("float", True),
                 "inspected_qty": ("float", False), "defective_qty": ("float", False),
                 "requested_date": ("date", False), "lot_number": ("str", False)},
    "qualification": {"site_code": ("ref:site", True), "part_number": ("ref:part", False),
                      "evidence_type": ("str", True), "reference": ("str", True), "revision": ("str", False),
                      "issued_date": ("date", False), "expiry_date": ("date", False),
                      "status": ("enum:valid|expired|pending|revoked", False)},
    "lots": {"part_number": ("ref:part", True), "plant_code": ("ref:plant", True), "lot_number": ("str", True),
             "qty": ("float", True), "status": ("enum:hold|quarantine|released|scrapped", True),
             "hold_reason": ("str", False), "expected_release_date": ("date", False), "as_of": ("date", True)},
    "site_closures": {"site_code": ("ref:site", True), "start_date": ("date", True), "end_date": ("date", True),
                      "reason": ("str", False)},
    # Batch 6: the wider chain
    "products": {"product_code": ("str", True), "name": ("str", True), "customer": ("str", False),
                 "plant_code": ("ref:plant", True), "build_per_day": ("float", False),
                 "price_per_unit": ("float", False), "margin_pct": ("float", False)},
    "bom": {"product_code": ("ref:product", True), "part_number": ("ref:part", True), "qty_per": ("float", True)},
    "tier2": {"site_code": ("ref:site", True), "tier2_code": ("str", True), "tier2_name": ("str", True),
              "material": ("str", True), "part_number": ("ref:part", False), "city": ("str", False),
              "country": ("str", False), "lat": ("lat", False), "lon": ("lon", False),
              "share_pct": ("float", False), "verified": ("bool", False)},
    # Batch 8: outside risk signals (files dropped by news, weather, credit and market-data feeds)
    "alerts": {"ref": ("str", True), "kind": ("enum:weather|flood|fire|quake|strike|port|unrest|other", True),
               "title": ("str", True), "source": ("str", False), "url": ("str", False), "lat": ("lat", False),
               "lon": ("lon", False), "radius_km": ("float", False), "country": ("str", False),
               "severity": ("enum:low|medium|high", True), "starts_on": ("date", True), "expected_days": ("int", False)},
    "financials": {"supplier_code": ("ref:supplier", True), "as_of": ("date", True), "source": ("str", False),
                   "rating": ("str", False), "default_prob_pct": ("float", False),
                   "bankruptcy_filing": ("bool", False), "going_concern": ("bool", False), "notes": ("str", False)},
    "country_risk": {"country": ("str", True), "as_of": ("date", True), "overall": ("int", True),
                     "political": ("int", False), "tariff_pct": ("float", False), "sanctions": ("bool", False),
                     "notes": ("str", False)},
    "commodity_prices": {"commodity": ("str", True), "as_of": ("date", True), "price": ("float", True),
                         "unit": ("str", False)},
    "part_commodities": {"part_number": ("ref:part", True), "commodity": ("str", True),
                         "qty_per_unit": ("float", True), "passthrough_pct": ("float", False)},
}

RATINGS = ["AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-",
           "B+", "B", "B-", "CCC+", "CCC", "CCC-", "CC", "C", "D"]


def template_csv(entity: str) -> str:
    return ",".join(TEMPLATES[entity].keys()) + "\n"


class RowError(Exception):
    pass


def _parse(value: str, typ: str, refs: dict, col: str, errors: list, unresolved: list):
    v = (value or "").strip()
    if v == "":
        return None  # blank = unknown, never zero
    try:
        if typ == "str":
            return v
        if typ == "int":
            return int(float(v))
        if typ == "float":
            return float(v)
        if typ in ("lat", "lon"):
            x, lim = float(v), (90 if typ == "lat" else 180)
            if not -lim <= x <= lim:
                errors.append(f"{col}: {x:g} is outside -{lim}..{lim}")
                return None
            return x
        if typ == "date":
            return date.fromisoformat(v)
        if typ == "time":
            return time.fromisoformat(v)
        if typ == "bool":
            if v.lower() in ("y", "yes", "true", "1"):
                return True
            if v.lower() in ("n", "no", "false", "0"):
                return False
            raise ValueError
        if typ.startswith("enum:"):
            opts = typ[5:].split("|")
            if v not in opts:
                errors.append(f"{col}: '{v}' not one of {', '.join(opts)}")
                return None
            return v
        if typ.startswith("ref:"):
            kind = typ[4:]
            obj = refs[kind].get(v)
            if obj is None:
                unresolved.append(f"{col}: '{v}' does not match any {kind}")
            return obj
    except ValueError:
        errors.append(f"{col}: cannot read '{v}' as {typ}")
        return None
    return v


def _refs(db: Session) -> dict:
    return {
        "supplier": {s.code: s for s in db.scalars(select(Supplier))},
        "site": {s.code: s for s in db.scalars(select(SupplierSite))},
        "part": {p.part_number: p for p in db.scalars(select(Part))},
        "plant": {p.code: p for p in db.scalars(select(Plant))},
        "pool": {p.code: p for p in db.scalars(select(CapacityPool))},
        "product": {p.code: p for p in db.scalars(select(Product))},
    }


# ---- per-entity: find existing by natural key, and the field values to set

def _find(db: Session, entity: str, r: dict):
    if entity == "suppliers":
        return db.scalars(select(Supplier).where(Supplier.code == r["supplier_code"])).first()
    if entity == "sites":
        return db.scalars(select(SupplierSite).where(SupplierSite.code == r["site_code"])).first()
    if entity == "parts":
        return db.scalars(select(Part).where(Part.part_number == r["part_number"])).first()
    if entity == "plants":
        return db.scalars(select(Plant).where(Plant.code == r["plant_code"])).first()
    if entity == "capacity_pools":
        return db.scalars(select(CapacityPool).where(CapacityPool.code == r["pool_code"])).first()
    if entity == "approved_sources":
        return db.scalars(select(ApprovedSource).where(
            ApprovedSource.part_id == r["part_number"].id, ApprovedSource.plant_id == r["plant_code"].id,
            ApprovedSource.site_id == r["site_code"].id)).first()
    if entity == "inventory":
        return db.scalars(select(InventorySnapshot).where(
            InventorySnapshot.part_id == r["part_number"].id, InventorySnapshot.plant_id == r["plant_code"].id,
            InventorySnapshot.as_of == r["as_of"])).first()
    if entity == "demand":
        return db.scalars(select(DemandLine).where(
            DemandLine.part_id == r["part_number"].id, DemandLine.plant_id == r["plant_code"].id,
            DemandLine.demand_date == r["demand_date"])).first()
    if entity == "po_lines":
        return db.scalars(select(POLine).where(POLine.po_number == r["po_number"],
                                               POLine.line_number == r["line_number"])).first()
    if entity == "receipts":
        return db.scalars(select(ReceiptRecord).where(ReceiptRecord.receipt_number == r["receipt_number"])).first()
    if entity == "qualification":
        return db.scalars(select(QualificationEvidence).where(
            QualificationEvidence.site_id == r["site_code"].id,
            QualificationEvidence.evidence_type == r["evidence_type"],
            QualificationEvidence.reference == r["reference"])).first()
    if entity == "lots":
        return db.scalars(select(InventoryLot).where(
            InventoryLot.part_id == r["part_number"].id, InventoryLot.plant_id == r["plant_code"].id,
            InventoryLot.lot_number == r["lot_number"])).first()
    if entity == "site_closures":
        return db.scalars(select(SiteClosure).where(SiteClosure.site_id == r["site_code"].id,
                                                    SiteClosure.start_date == r["start_date"])).first()
    if entity == "products":
        return db.scalars(select(Product).where(Product.code == r["product_code"])).first()
    if entity == "bom":
        return db.scalars(select(BomLine).where(BomLine.product_id == r["product_code"].id,
                                                BomLine.part_id == r["part_number"].id)).first()
    if entity == "alerts":
        return db.scalars(select(RiskAlert).where(RiskAlert.ref == r["ref"])).first()
    if entity == "financials":
        return db.scalars(select(SupplierFinancial).where(
            SupplierFinancial.supplier_id == r["supplier_code"].id, SupplierFinancial.as_of == r["as_of"],
            SupplierFinancial.source == (r.get("source") or ""))).first()
    if entity == "country_risk":
        return db.scalars(select(CountryRisk).where(CountryRisk.country == r["country"],
                                                    CountryRisk.as_of == r["as_of"])).first()
    if entity == "commodity_prices":
        return db.scalars(select(CommodityPrice).where(CommodityPrice.commodity == r["commodity"],
                                                       CommodityPrice.as_of == r["as_of"])).first()
    if entity == "part_commodities":
        return db.scalars(select(PartCommodity).where(PartCommodity.part_id == r["part_number"].id,
                                                      PartCommodity.commodity == r["commodity"])).first()
    if entity == "tier2":
        return db.scalars(select(Tier2Link).where(Tier2Link.site_id == r["site_code"].id,
                                                  Tier2Link.tier2_code == r["tier2_code"],
                                                  Tier2Link.material == r["material"])).first()
    raise KeyError(entity)


def _values(entity: str, r: dict) -> tuple[type, dict]:
    def idof(k):
        return r[k].id if r.get(k) is not None else None

    if entity == "suppliers":
        v = {"code": r["supplier_code"], "name": r["name"], "country": r.get("country") or "",
             "owner": r.get("owner") or ""}
        # screening is kept when a re-import leaves the columns out or blank
        for k in ("compliance_status", "compliance_screened_on", "compliance_notes"):
            if r.get(k) is not None:
                v[k] = r[k]
        return Supplier, v
    if entity == "sites":
        v = {"code": r["site_code"], "supplier_id": idof("supplier_code"), "name": r["name"],
             "city": r.get("city") or "", "country": r.get("country") or ""}
        _location(v, r)
        return SupplierSite, v
    if entity == "parts":
        return Part, {"part_number": r["part_number"], "description": r["description"], "uom": r["uom"],
                      "criticality": r["criticality"], "current_revision": r["current_revision"],
                      "unit_cost": r.get("unit_cost") or 0,
                      "shortage_cost_per_unit_day": r.get("shortage_cost_per_unit_day"),
                      **({"sole_source": r["sole_source"]} if r.get("sole_source") is not None else {})}
    if entity == "plants":
        v = {"code": r["plant_code"], "name": r["name"]}
        if r.get("receipt_cutoff") is not None:
            v["receipt_cutoff"] = r["receipt_cutoff"]
        if r.get("inspection_days") is not None:
            v["inspection_days"] = r["inspection_days"]
        for k in ("city", "country"):
            if r.get(k) is not None:
                v[k] = r[k]
        _location(v, r)
        return Plant, v
    if entity == "capacity_pools":
        return CapacityPool, {"code": r["pool_code"], "site_id": idof("site_code"), "part_id": idof("part_number"),
                              "capacity_units": r.get("capacity_units"), "period_days": r.get("period_days") or 7,
                              "allocation_known": r.get("allocation_known") is not False,
                              "verified": bool(r.get("verified"))}
    if entity == "approved_sources":
        v = {"part_id": idof("part_number"), "plant_id": idof("plant_code"), "site_id": idof("site_code")}
        for k in ("role", "approval_status", "approved_revision", "unit_price", "premium_per_unit",
                  "activation_days", "production_days", "transit_days", "tooling_lead_days", "freight_cost",
                  "min_order_qty", "order_multiple"):
            v[k] = r.get(k)
        v["tooling_status"] = r.get("tooling_status") or "unknown"
        v["capacity_pool_id"] = idof("capacity_pool_code")
        v["buyer"] = r.get("buyer") or ""
        return ApprovedSource, v
    if entity == "inventory":
        return InventorySnapshot, {"part_id": idof("part_number"), "plant_id": idof("plant_code"),
                                   "as_of": r["as_of"], "usable_qty": r["usable_qty"],
                                   "quarantined_qty": r.get("quarantined_qty") or 0}
    if entity == "demand":
        return DemandLine, {"part_id": idof("part_number"), "plant_id": idof("plant_code"),
                            "demand_date": r["demand_date"], "qty": r["qty"], "firm_qty": r.get("firm_qty")}
    if entity == "po_lines":
        return POLine, {"po_number": r["po_number"], "line_number": r["line_number"],
                        "part_id": idof("part_number"), "plant_id": idof("plant_code"), "site_id": idof("site_code"),
                        "qty": r["qty"], "uom": r.get("uom") or "EA", "order_date": r.get("order_date"),
                        "commit_date": r.get("commit_date"), "arrival_time": r.get("arrival_time"),
                        "confirmed": bool(r.get("confirmed")), "in_transit": bool(r.get("in_transit")),
                        "status": r.get("status") or "open", "buyer": r.get("buyer") or ""}
    if entity == "receipts":
        return ReceiptRecord, {"receipt_number": r["receipt_number"], "po_number": r.get("po_number") or "",
                               "part_id": idof("part_number"), "plant_id": idof("plant_code"),
                               "site_id": idof("site_code"), "order_date": r.get("order_date"),
                               "commit_date": r.get("commit_date"), "requested_date": r.get("requested_date"),
                               "received_date": r["received_date"],
                               "qty": r["qty"], "inspected_qty": r.get("inspected_qty") or 0,
                               "defective_qty": r.get("defective_qty") or 0,
                               # kept when a re-import leaves the column out
                               **({"lot_number": r["lot_number"]} if r.get("lot_number") else {})}
    if entity == "qualification":
        return QualificationEvidence, {"site_id": idof("site_code"), "part_id": idof("part_number"),
                                       "evidence_type": r["evidence_type"], "reference": r["reference"],
                                       "revision": r.get("revision"), "issued_date": r.get("issued_date"),
                                       "expiry_date": r.get("expiry_date"), "status": r.get("status") or "valid"}
    if entity == "lots":
        return InventoryLot, {"part_id": idof("part_number"), "plant_id": idof("plant_code"),
                              "lot_number": r["lot_number"], "qty": r["qty"], "status": r["status"],
                              "hold_reason": r.get("hold_reason") or "",
                              "expected_release_date": r.get("expected_release_date"), "as_of": r["as_of"]}
    if entity == "site_closures":
        return SiteClosure, {"site_id": idof("site_code"), "start_date": r["start_date"], "end_date": r["end_date"],
                             "reason": r.get("reason") or ""}
    if entity == "products":
        return Product, {"code": r["product_code"], "name": r["name"], "customer": r.get("customer") or "",
                         "plant_id": idof("plant_code"), "build_per_day": r.get("build_per_day"),
                         "price_per_unit": r.get("price_per_unit"),
                         **({"margin_pct": r["margin_pct"]} if r.get("margin_pct") is not None else {})}
    if entity == "bom":
        return BomLine, {"product_id": idof("product_code"), "part_id": idof("part_number"), "qty_per": r["qty_per"]}
    if entity == "tier2":
        v = {"site_id": idof("site_code"), "tier2_code": r["tier2_code"], "tier2_name": r["tier2_name"],
             "material": r["material"], "part_id": idof("part_number"), "city": r.get("city") or "",
             "country": r.get("country") or "", "share_pct": r.get("share_pct"), "verified": bool(r.get("verified"))}
        _location(v, r)
        return Tier2Link, v
    if entity == "alerts":  # triage fields (status, note, incident) are never touched by a re-import
        v = {"ref": r["ref"], "kind": r["kind"], "title": r["title"], "source": r.get("source") or "",
             "url": r.get("url") or "", "radius_km": r.get("radius_km"), "country": r.get("country") or "",
             "severity": r["severity"], "starts_on": r["starts_on"], "expected_days": r.get("expected_days") or 7}
        _location(v, r)
        return RiskAlert, v
    if entity == "financials":
        return SupplierFinancial, {"supplier_id": idof("supplier_code"), "as_of": r["as_of"],
                                   "source": r.get("source") or "", "rating": (r.get("rating") or "").upper() or None,
                                   "default_prob_pct": r.get("default_prob_pct"),
                                   "bankruptcy_filing": bool(r.get("bankruptcy_filing")),
                                   "going_concern": bool(r.get("going_concern")), "notes": r.get("notes") or ""}
    if entity == "country_risk":
        return CountryRisk, {"country": r["country"], "as_of": r["as_of"], "overall": r["overall"],
                             "political": r.get("political"), "tariff_pct": r.get("tariff_pct"),
                             "sanctions": bool(r.get("sanctions")), "notes": r.get("notes") or ""}
    if entity == "commodity_prices":
        return CommodityPrice, {"commodity": r["commodity"], "as_of": r["as_of"], "price": r["price"],
                                "unit": r.get("unit") or ""}
    if entity == "part_commodities":
        return PartCommodity, {"part_id": idof("part_number"), "commodity": r["commodity"],
                               "qty_per_unit": r["qty_per_unit"],
                               "passthrough_pct": 100.0 if r.get("passthrough_pct") is None else r["passthrough_pct"]}
    raise KeyError(entity)


def _signal_checks(entity: str, p: dict, raw: dict) -> list[str]:
    e = []

    def rng(k, lo, hi, lo_open=False):
        v = p.get(k)
        if v is not None and (v < lo or v > hi or (lo_open and v == lo)):
            e.append(f"{k}: must be more than {lo:g}" if lo_open else f"{k}: must be between {lo:g} and {hi:g}")

    if entity == "alerts":
        has_point = p.get("lat") is not None and p.get("lon") is not None
        if has_point and p.get("radius_km") is None:
            e.append("radius_km: required with coordinates")
        if not has_point and not (p.get("country") or "").strip():
            e.append("give a location (lat, lon, radius_km) or a country")
        rng("radius_km", 1, 3000)
        rng("expected_days", 1, 120)
    elif entity == "financials":
        rt = (p.get("rating") or "").upper()
        if rt and rt not in RATINGS:
            e.append(f"rating: '{p['rating']}' is not on the AAA..D scale")
        rng("default_prob_pct", 0, 100)
    elif entity == "country_risk":
        rng("overall", 1, 5)
        rng("political", 1, 5)
        rng("tariff_pct", 0, 1000)
    elif entity == "commodity_prices":
        rng("price", 0, 1e12, lo_open=True)
    elif entity == "part_commodities":
        rng("qty_per_unit", 0, 1e9, lo_open=True)
        rng("passthrough_pct", 0, 100)
    return e


def _location(v: dict, r: dict):
    """Coordinates come as a pair. A file without them leaves the stored ones alone."""
    if r.get("lat") is not None and r.get("lon") is not None:
        v["lat"], v["lon"] = r["lat"], r["lon"]


def _key(entity: str, raw: dict) -> str:
    keys = {"suppliers": ["supplier_code"], "sites": ["site_code"], "parts": ["part_number"],
            "plants": ["plant_code"], "capacity_pools": ["pool_code"], "approved_sources": ["part_number", "plant_code", "site_code"],
            "inventory": ["part_number", "plant_code", "as_of"], "demand": ["part_number", "plant_code", "demand_date"],
            "po_lines": ["po_number", "line_number"], "receipts": ["receipt_number"],
            "qualification": ["site_code", "evidence_type", "reference"],
            "lots": ["part_number", "plant_code", "lot_number"], "site_closures": ["site_code", "start_date"],
            "products": ["product_code"], "bom": ["product_code", "part_number"],
            "tier2": ["site_code", "tier2_code", "material"], "alerts": ["ref"],
            "financials": ["supplier_code", "as_of", "source"], "country_risk": ["country", "as_of"],
            "commodity_prices": ["commodity", "as_of"], "part_commodities": ["part_number", "commodity"]}[entity]
    return "|".join((raw.get(k) or "").strip() for k in keys)


def count_rows(content: str) -> int:
    """Data rows in a CSV (header and blank lines not counted). Quoted line breaks stay in one row."""
    try:
        return max(0, sum(1 for r in csv.reader(io.StringIO(content.lstrip("\ufeff"))) if any(c.strip() for c in r)) - 1)
    except csv.Error:
        return content.count("\n")  # malformed: fall back to lines; analyse() reports the error itself


def analyse(db: Session, entity: str, content: str) -> dict:
    if entity not in TEMPLATES:
        raise ValueError(f"unknown entity {entity}")
    spec = TEMPLATES[entity]
    refs = _refs(db)
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing_cols = [c for c, (_, req) in spec.items() if req and c not in header]
    unknown_cols = [c for c in header if c not in spec]
    rows = []
    seen: dict[str, int] = {}
    if missing_cols:
        return {"entity": entity, "header_errors": [f"missing required column{'' if len(missing_cols) == 1 else 's'}: {', '.join(missing_cols)}"],
                "unknown_columns": unknown_cols, "rows": [], "counts": {"error": 0}}
    for n, raw in enumerate(reader, start=2):  # line 1 = header
        raw = {(k or "").strip(): v for k, v in raw.items()}
        errors: list[str] = []
        unresolved: list[str] = []
        parsed = {}
        for col, (typ, req) in spec.items():
            val = _parse(raw.get(col, ""), typ, refs, col, errors, unresolved)
            if req and val is None and not any(e.startswith(col) for e in errors + unresolved):
                errors.append(f"{col}: required")
            parsed[col] = val
        key = _key(entity, raw)
        if key in seen:
            errors.append(f"duplicate of line {seen[key]} in this file (same key {key})")
        else:
            seen[key] = n
        if entity in ("inventory",) and parsed.get("usable_qty") is not None and parsed["usable_qty"] < 0:
            errors.append("usable_qty: cannot be negative")
        if entity == "lots" and parsed.get("qty") is not None and parsed["qty"] < 0:
            errors.append("qty: cannot be negative")
        if "lat" in spec and (raw.get("lat") or "").strip() != "" and (raw.get("lon") or "").strip() == "" \
                or "lat" in spec and (raw.get("lon") or "").strip() != "" and (raw.get("lat") or "").strip() == "":
            errors.append("lat/lon: give both coordinates or neither")
        if entity == "bom" and parsed.get("qty_per") is not None and parsed["qty_per"] <= 0:
            errors.append("qty_per: must be more than 0")
        if entity == "tier2" and parsed.get("share_pct") is not None and not 0 < parsed["share_pct"] <= 100:
            errors.append("share_pct: must be between 0 and 100")
        errors += _signal_checks(entity, parsed, raw)
        if entity == "products":
            for k in ("build_per_day", "price_per_unit"):
                if parsed.get(k) is not None and parsed[k] < 0:
                    errors.append(f"{k}: cannot be negative")
        if entity == "demand" and parsed.get("firm_qty") is not None:
            if parsed["firm_qty"] < 0:
                errors.append("firm_qty: cannot be negative")
            elif parsed.get("qty") is not None and parsed["firm_qty"] > parsed["qty"]:
                errors.append("firm_qty: is more than qty (qty is the total: firm orders plus forecast)")
        if entity == "products" and parsed.get("margin_pct") is not None and not -100 <= parsed["margin_pct"] <= 100:
            errors.append("margin_pct: must be between -100 and 100")
        if entity == "suppliers" and parsed.get("compliance_status") and parsed.get("compliance_screened_on") is None:
            errors.append("compliance_screened_on: required when compliance_status is given")
        if entity == "site_closures" and parsed.get("start_date") and parsed.get("end_date") \
                and parsed["end_date"] < parsed["start_date"]:
            errors.append("end_date: is before start_date")
        row = {"line": n, "key": key, "errors": errors, "unresolved": unresolved, "changes": {}}
        if errors or unresolved:
            row["action"] = "error"
        else:
            existing = _find(db, entity, parsed)
            model, vals = _values(entity, parsed)
            if existing is None:
                row["action"] = "create"
            else:
                diff = {k: [_s(getattr(existing, k)), _s(v)] for k, v in vals.items() if getattr(existing, k) != v}
                row["action"] = "update" if diff else "unchanged"
                row["changes"] = diff
        row["_parsed"] = parsed
        rows.append(row)
    counts = {}
    for r in rows:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    return {"entity": entity, "header_errors": [], "unknown_columns": unknown_cols, "rows": rows, "counts": counts}


def _s(v: Any):
    if isinstance(v, (date, time, datetime)):
        return v.isoformat()
    return v


def public(result: dict) -> dict:
    return {**result, "rows": [{k: v for k, v in r.items() if k != "_parsed"} for r in result["rows"]]}


def preview(db: Session, entity: str, content: str, filename: str, user: str) -> dict:
    res = analyse(db, entity, content)
    batch = ImportBatch(entity=entity, filename=filename, content=content, created_by=user,
                        summary={"counts": res["counts"], "header_errors": res["header_errors"]})
    db.add(batch)
    db.commit()
    return {"batch_id": batch.id, **public(res)}


def commit(db: Session, batch: ImportBatch, user: str) -> dict:
    """Apply valid rows. Rows with errors are skipped and reported."""
    if batch.status == "committed":
        raise ValueError("batch already committed")
    res = analyse(db, batch.entity, batch.content)
    if res["header_errors"]:
        raise ValueError("; ".join(res["header_errors"]))
    now = utcnow()
    applied = {"create": 0, "update": 0, "unchanged": 0, "error": 0}
    # part/plant pairs that already had a demand schedule before this batch
    had_demand = set(tuple(r) for r in db.execute(select(DemandLine.part_id, DemandLine.plant_id).distinct())) \
        if batch.entity == "demand" else set()
    for row in res["rows"]:
        applied[row["action"]] += 1
        if row["action"] not in ("create", "update"):
            continue
        parsed = row["_parsed"]
        model, vals = _values(batch.entity, parsed)
        existing = _find(db, batch.entity, parsed)
        if hasattr(model, "import_batch_id"):
            vals["import_batch_id"] = batch.id
        if hasattr(model, "imported_at"):
            vals["imported_at"] = now
        if existing is None:
            obj = model(**vals)
            if batch.entity == "demand" and (vals["part_id"], vals["plant_id"]) in had_demand:
                obj.changed_at = now  # new dated demand on an existing schedule = pull-in / addition
            if batch.entity == "po_lines":
                obj.original_commit_date = vals.get("commit_date")
            db.add(obj)
            db.flush()
            if batch.entity == "demand":
                db.add(DemandHistory(part_id=obj.part_id, plant_id=obj.plant_id, demand_date=obj.demand_date,
                                     old_qty=None, new_qty=obj.qty, recorded_at=now, import_batch_id=batch.id))
            if batch.entity == "po_lines":
                db.add(POCommitHistory(po_line_id=obj.id, commit_date=obj.commit_date, recorded_at=now,
                                       import_batch_id=batch.id))
        else:
            if batch.entity == "po_lines" and existing.commit_date != vals.get("commit_date"):
                existing.previous_commit_date = existing.commit_date
                existing.commit_changed_at = now
                if existing.original_commit_date is None:
                    existing.original_commit_date = vals.get("commit_date")
                db.add(POCommitHistory(po_line_id=existing.id, commit_date=vals.get("commit_date"),
                                       recorded_at=now, import_batch_id=batch.id))
            if batch.entity == "demand" and existing.qty != vals["qty"]:
                db.add(DemandHistory(part_id=existing.part_id, plant_id=existing.plant_id,
                                     demand_date=existing.demand_date, old_qty=existing.qty, new_qty=vals["qty"],
                                     recorded_at=now, import_batch_id=batch.id))
                existing.previous_qty = existing.qty
                existing.changed_at = now
            for k, v in vals.items():
                setattr(existing, k, v)
    batch.status = "committed"
    batch.committed_at = now
    batch.summary = {"counts": res["counts"], "applied": applied,
                     "errors": [{"line": r["line"], "errors": r["errors"], "unresolved": r["unresolved"]}
                                for r in res["rows"] if r["action"] == "error"]}
    db.flush()
    return batch.summary
