"""Synthetic demo data.

Dates are relative to ``today()`` so the demo always looks current. The seed
writes dated sample CSVs to ``samples/`` and loads them through the real
importer (preview -> commit), including a second PO and demand import so the
Daily Exceptions queue shows real snapshot changes.

    python -m app.seed            # reset + seed
"""
from __future__ import annotations

import csv
import io
import random
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import evaluation as EV, importer, portal as PT, queue, services as S
from .db import BACKEND_DIR, Base
from .models import (utcnow, ExecSnapshot, InventorySnapshot, CorrectiveAction, CorrectiveActionEvent, Action, ApprovedSource, Assessment, CapacityPool, Decision, ExceptionEvent, ExceptionItem,
                     ImportBatch, Incident, Part, Plant, Scenario,
                     ChaseMessage, POLine, Supplier, SupplierSite, SupplierStatusDecision, Survey, User)
from .services import today

SAMPLES = BACKEND_DIR.parent / "samples"

USERS = [
    ("ana.buyer", "Ana Ortiz", "analyst", "Buyer"),
    ("raj.planner", "Raj Patel", "analyst", "Production planner"),
    ("quinn.sqe", "Quinn Li", "analyst", "Supplier quality engineer"),
    ("pat.approver", "Pat Morgan", "approver", "Supply chain manager (approver)"),
    ("val.viewer", "Val Brooks", "viewer", "Read-only viewer"),
]


def _csv(rows: list[dict], cols: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})
    return buf.getvalue()


def next_monday(t: date) -> date:
    return t + timedelta(days=(7 - t.weekday()) % 7 or 7)


def build_csvs(t: date) -> list[tuple[str, str, str]]:
    """Returns [(entity, filename, content)] in load order."""
    D = lambda n: (t + timedelta(days=n)).isoformat()  # noqa: E731
    files = []

    def add(entity, fname, rows):
        files.append((entity, fname, _csv(rows, list(importer.TEMPLATES[entity].keys()))))

    add("suppliers", "suppliers.csv", [
        # compliance screening (Batch 15): Flexline's is over a year old; Sensorix has an open question
        {"supplier_code": "ACME", "name": "Acme Seals & Stampings", "country": "MX", "owner": "ana.buyer",
         "compliance_status": "clear", "compliance_screened_on": D(-95)},
        {"supplier_code": "NORTH", "name": "Northline Gaskets", "country": "US", "owner": "ana.buyer",
         "compliance_status": "clear", "compliance_screened_on": D(-140)},
        {"supplier_code": "SEALTEC", "name": "Sealtec Industrial", "country": "MX", "owner": "raj.planner",
         "compliance_status": "clear", "compliance_screened_on": D(-60)},
        {"supplier_code": "PRECV", "name": "Precision Valve Co.", "country": "US", "owner": "ana.buyer",
         "compliance_status": "clear", "compliance_screened_on": D(-210)},
        {"supplier_code": "FLOWC", "name": "Flowcore Controls", "country": "US", "owner": "ana.buyer",
         "compliance_status": "clear", "compliance_screened_on": D(-30)},
        {"supplier_code": "FLEX", "name": "Flexline Hose", "country": "US", "owner": "raj.planner",
         "compliance_status": "clear", "compliance_screened_on": D(-400)},
        {"supplier_code": "SENSX", "name": "Sensorix", "country": "MY", "owner": "quinn.sqe",
         "compliance_status": "review", "compliance_screened_on": D(-6),
         "compliance_notes": "Possible match on a forced-labour entity list for a sub-tier electronics supplier; "
                             "sub-tier list requested"},
        {"supplier_code": "OMNI", "name": "Omni Sensors", "country": "US", "owner": "quinn.sqe",
         "compliance_status": "clear", "compliance_screened_on": D(-45)},
    ])
    add("sites", "sites.csv", [
        {"site_code": "ACME-MTY", "supplier_code": "ACME", "name": "Acme Monterrey Plant 2", "city": "Monterrey", "country": "MX", "lat": 25.6866, "lon": -100.3161},
        {"site_code": "ACME-SAL", "supplier_code": "ACME", "name": "Acme Saltillo", "city": "Saltillo", "country": "MX", "lat": 25.4232, "lon": -101.0053},
        {"site_code": "NORTH-AKR", "supplier_code": "NORTH", "name": "Northline Akron", "city": "Akron", "country": "US", "lat": 41.0814, "lon": -81.519},
        {"site_code": "SEAL-QRO", "supplier_code": "SEALTEC", "name": "Sealtec Queretaro", "city": "Queretaro", "country": "MX", "lat": 20.5888, "lon": -100.3899},
        {"site_code": "PV-NSH", "supplier_code": "PRECV", "name": "Precision Valve Nashville", "city": "Nashville", "country": "US", "lat": 36.1627, "lon": -86.7816},
        {"site_code": "FLOW-IND", "supplier_code": "FLOWC", "name": "Flowcore Indianapolis", "city": "Indianapolis", "country": "US", "lat": 39.7684, "lon": -86.1581},
        {"site_code": "FLEX-ELP", "supplier_code": "FLEX", "name": "Flexline El Paso", "city": "El Paso", "country": "US", "lat": 31.7619, "lon": -106.485},
        {"site_code": "SENS-PEN", "supplier_code": "SENSX", "name": "Sensorix Penang", "city": "Penang", "country": "MY", "lat": 5.4141, "lon": 100.3288},
        {"site_code": "OMNI-SJC", "supplier_code": "OMNI", "name": "Omni Sensors San Jose", "city": "San Jose", "country": "US", "lat": 37.3382, "lon": -121.8863},
    ])
    add("plants", "plants.csv", [
        {"plant_code": "PLT-A", "name": "Dayton Assembly", "receipt_cutoff": "14:00", "inspection_days": 1,
         "city": "Dayton", "country": "US", "lat": 39.7589, "lon": -84.1916},
        {"plant_code": "PLT-B", "name": "Juarez Assembly", "receipt_cutoff": "15:00", "inspection_days": 0,
         "city": "Ciudad Juarez", "country": "MX", "lat": 31.6904, "lon": -106.4245},
    ])
    add("parts", "parts.csv", [
        {"part_number": "GSK-100", "description": "Cylinder head gasket", "uom": "EA", "criticality": "A", "current_revision": "C", "unit_cost": 4.10, "shortage_cost_per_unit_day": 12},
        {"part_number": "BRK-200", "description": "Pump mounting bracket", "uom": "EA", "criticality": "B", "current_revision": "B", "unit_cost": 7.80},
        {"part_number": "SEN-300", "description": "Oil pressure sensor", "uom": "EA", "criticality": "A", "current_revision": "D", "unit_cost": 18.50, "shortage_cost_per_unit_day": 25},
        {"part_number": "VLV-400", "description": "Coolant control valve", "uom": "EA", "criticality": "A", "current_revision": "A", "unit_cost": 22.00, "shortage_cost_per_unit_day": 40},
        {"part_number": "HSE-500", "description": "Coolant hose assembly", "uom": "EA", "criticality": "B", "current_revision": "E", "unit_cost": 5.25, "sole_source": "yes"},
        {"part_number": "CLP-600", "description": "Hose clamp 32mm", "uom": "EA", "criticality": "C", "current_revision": "A", "unit_cost": 0.40},
    ])
    add("capacity_pools", "capacity_pools.csv", [
        {"pool_code": "NORTH-GSK", "site_code": "NORTH-AKR", "part_number": "GSK-100", "capacity_units": 500, "period_days": 7, "allocation_known": "yes", "verified": "yes"},
        {"pool_code": "FLOW-VLV", "site_code": "FLOW-IND", "part_number": "VLV-400", "capacity_units": 400, "period_days": 7, "allocation_known": "no", "verified": "no"},
    ])
    S = lambda part, plant, site, role, **kw: {"part_number": part, "plant_code": plant, "site_code": site, "role": role, **kw}  # noqa
    add("approved_sources", "approved_sources.csv", [
        S("GSK-100", "PLT-A", "ACME-MTY", "primary", approval_status="approved", approved_revision="C", unit_price=4.10,
          activation_days=0, production_days=3, transit_days=2, tooling_status="ready", buyer="ana.buyer"),
        S("GSK-100", "PLT-A", "NORTH-AKR", "alternate", approval_status="approved", approved_revision="C", unit_price=4.10,
          premium_per_unit=1.20, activation_days=1, production_days=2, transit_days=2, tooling_status="ready",
          capacity_pool_code="NORTH-GSK", freight_cost=180, buyer="ana.buyer"),
        S("GSK-100", "PLT-B", "SEAL-QRO", "primary", approval_status="approved", approved_revision="C", unit_price=3.95,
          activation_days=0, production_days=4, transit_days=1, tooling_status="ready", buyer="raj.planner"),
        S("GSK-100", "PLT-B", "NORTH-AKR", "alternate", approval_status="approved", approved_revision="C", unit_price=3.95,
          premium_per_unit=1.35, activation_days=1, production_days=2, transit_days=3, tooling_status="ready",
          capacity_pool_code="NORTH-GSK", freight_cost=260, buyer="raj.planner"),
        S("BRK-200", "PLT-A", "ACME-MTY", "primary", approval_status="approved", approved_revision="B", unit_price=7.80,
          activation_days=0, production_days=5, transit_days=2, tooling_status="ready", buyer="ana.buyer"),
        S("VLV-400", "PLT-A", "PV-NSH", "primary", approval_status="approved", approved_revision="A", unit_price=22.0,
          activation_days=0, production_days=6, transit_days=1, tooling_status="ready", buyer="ana.buyer"),
        S("VLV-400", "PLT-A", "FLOW-IND", "alternate", approval_status="approved", approved_revision="A", unit_price=22.0,
          premium_per_unit=3.10, activation_days=5, production_days=4, transit_days=3, tooling_status="ready",
          tooling_lead_days=0, capacity_pool_code="FLOW-VLV", freight_cost=300, buyer="ana.buyer", min_order_qty=250, order_multiple=50),
        S("HSE-500", "PLT-B", "FLEX-ELP", "primary", approval_status="approved", approved_revision="E", unit_price=5.25,
          activation_days=0, production_days=3, transit_days=1, tooling_status="ready", buyer="raj.planner"),
        S("SEN-300", "PLT-B", "SENS-PEN", "primary", approval_status="approved", approved_revision="D", unit_price=18.5,
          activation_days=0, production_days=10, transit_days=21, tooling_status="ready", buyer="quinn.sqe"),
        # incomplete source data: no lead times, revision, capacity or premium
        S("SEN-300", "PLT-B", "OMNI-SJC", "alternate", approval_status="conditional", buyer="quinn.sqe"),
    ])

    # Inventory: GSK-100@A has 600 usable + 150 quarantined (excluded). SEN-300@B snapshot is stale.
    m = next_monday(t)
    weekdays_through = lambda end: sum(1 for i in range((end - t).days + 1) if (t + timedelta(days=i)).weekday() < 5)  # noqa
    hose_stock = 50 * weekdays_through(m + timedelta(days=1)) + 20  # lasts to Tuesday, short Wednesday
    add("inventory", "inventory.csv", [
        {"part_number": "GSK-100", "plant_code": "PLT-A", "as_of": D(0), "usable_qty": 600, "quarantined_qty": 150},
        {"part_number": "GSK-100", "plant_code": "PLT-B", "as_of": D(0), "usable_qty": 800, "quarantined_qty": 0},
        {"part_number": "BRK-200", "plant_code": "PLT-A", "as_of": D(0), "usable_qty": 320, "quarantined_qty": 0},
        {"part_number": "VLV-400", "plant_code": "PLT-A", "as_of": D(0), "usable_qty": 600, "quarantined_qty": 0},
        {"part_number": "HSE-500", "plant_code": "PLT-B", "as_of": D(0), "usable_qty": hose_stock, "quarantined_qty": 0},
        {"part_number": "SEN-300", "plant_code": "PLT-B", "as_of": D(-9), "usable_qty": 1400, "quarantined_qty": 40},
    ])

    demand = []
    for i in range(42):
        d = t + timedelta(days=i)
        demand.append({"part_number": "GSK-100", "plant_code": "PLT-A", "demand_date": d.isoformat(), "qty": 100})
        # PLT-B gaskets: firm customer orders for two weeks, then mostly forecast (Batch 15)
        demand.append({"part_number": "GSK-100", "plant_code": "PLT-B", "demand_date": d.isoformat(), "qty": 60,
                       "firm_qty": 60 if i < 14 else 20})
        demand.append({"part_number": "VLV-400", "plant_code": "PLT-A", "demand_date": d.isoformat(), "qty": 100})
        demand.append({"part_number": "SEN-300", "plant_code": "PLT-B", "demand_date": d.isoformat(), "qty": 30})
        if d.weekday() < 5:
            demand.append({"part_number": "BRK-200", "plant_code": "PLT-A", "demand_date": d.isoformat(), "qty": 40})
            demand.append({"part_number": "HSE-500", "plant_code": "PLT-B", "demand_date": d.isoformat(), "qty": 50})
            demand.append({"part_number": "CLP-600", "plant_code": "PLT-B", "demand_date": d.isoformat(), "qty": 200})
    add("demand", "demand_v1.csv", demand)

    P = lambda po, ln, part, plant, site, qty, commit, **kw: {  # noqa: E731
        "po_number": po, "line_number": ln, "part_number": part, "plant_code": plant, "site_code": site,
        "qty": qty, "commit_date": commit, "status": "open", "confirmed": "yes", "in_transit": "no", "uom": "EA", **kw}
    po_v1 = [
        P("PO-4488", 1, "GSK-100", "PLT-A", "ACME-MTY", 200, D(1), in_transit="yes", order_date=D(-20), buyer="ana.buyer"),
        P("PO-4500", 1, "GSK-100", "PLT-A", "ACME-MTY", 400, D(3), order_date=D(-14), buyer="ana.buyer"),
        P("PO-4500", 2, "GSK-100", "PLT-A", "ACME-MTY", 8, D(8), uom="BOX", order_date=D(-14), buyer="ana.buyer",
          arrival_time="10:00"),
        P("PO-4512", 1, "GSK-100", "PLT-A", "ACME-MTY", 1200, D(16), confirmed="no", order_date=D(-5), buyer="ana.buyer"),
        P("PO-4470", 1, "BRK-200", "PLT-A", "ACME-MTY", 300, D(-2), order_date=D(-30), buyer="ana.buyer"),
        P("PO-4501", 1, "BRK-200", "PLT-A", "ACME-MTY", 500, D(6), order_date=D(-10), buyer="ana.buyer"),
        P("PO-6120", 1, "GSK-100", "PLT-B", "SEAL-QRO", 600, D(9), order_date=D(-12), buyer="raj.planner"),
        P("PO-5300", 1, "VLV-400", "PLT-A", "PV-NSH", 700, D(5), order_date=D(-21), buyer="ana.buyer"),
        P("PO-5301", 1, "VLV-400", "PLT-A", "PV-NSH", 700, D(12), order_date=D(-14), buyer="ana.buyer"),
        P("PO-7710", 1, "HSE-500", "PLT-B", "FLEX-ELP", 500, m.isoformat(), order_date=D(-18), buyer="raj.planner",
          arrival_time="09:00"),
        P("PO-8800", 1, "SEN-300", "PLT-B", "SENS-PEN", 900, D(6), confirmed="no", order_date=D(-40), buyer="quinn.sqe"),
    ]
    add("po_lines", "po_lines_v1.csv", po_v1)

    rng = random.Random(42)
    profile = {  # site: (part, plant, on-time prob, defect rate)
        "ACME-MTY": [("GSK-100", "PLT-A", 0.86, 0.0016), ("BRK-200", "PLT-A", 0.8, 0.0009)],
        "NORTH-AKR": [("GSK-100", "PLT-B", 0.95, 0.0004)],
        "SEAL-QRO": [("GSK-100", "PLT-B", 0.91, 0.0007)],
        "PV-NSH": [("VLV-400", "PLT-A", 0.93, 0.0003)],
        "FLOW-IND": [("VLV-400", "PLT-A", 0.97, 0.0002)],
        "FLEX-ELP": [("HSE-500", "PLT-B", 0.78, 0.0011)],
        "SENS-PEN": [("SEN-300", "PLT-B", 0.7, 0.0025)],
    }
    recs = []
    n = 0
    req_rng = random.Random(7)  # separate stream: keeps the commitment-based history unchanged
    for site, items in profile.items():
        for part, plant, otp, dr in items:
            for k in range(26):  # weekly receipts for ~6 months
                n += 1
                commit = t - timedelta(days=7 * k + 3)
                late = 0 if rng.random() < otp else rng.randint(1, 6)
                received = commit + timedelta(days=late)
                if received > t:
                    continue
                qty = rng.choice([400, 500, 600, 800])
                insp = qty if rng.random() < 0.8 else 0
                defects = sum(1 for _ in range(insp) if rng.random() < dr)
                row = ({"receipt_number": f"RC-{n:05d}", "po_number": f"PO-H{n:04d}", "part_number": part,
                             "plant_code": plant, "site_code": site,
                             "order_date": (commit - timedelta(days=rng.randint(12, 24))).isoformat(),
                             "commit_date": commit.isoformat(), "received_date": received.isoformat(),
                             "qty": qty, "inspected_qty": insp, "defective_qty": defects,
                             "lot_number": f"{site.split('-')[0]}-{received:%y%m%d}",  # supplier lot per shipment
                             # the buyer often asked for earlier than the supplier committed
                             "requested_date": (commit - timedelta(days=req_rng.choice([0] * 9 + [2, 4]))).isoformat()})
                # nothing shipped from Nashville while the tornado damage was repaired (see _seed_past_incident)
                if site == "PV-NSH" and t - timedelta(days=PAST_DAYS) <= received < t - timedelta(days=PAST_DAYS - 17):
                    continue
                recs.append(row)
    add("receipts", "receipts.csv", recs)

    add("qualification", "qualification.csv", [
        {"site_code": "ACME-MTY", "evidence_type": "IATF16949", "reference": "IATF-0391-MX", "issued_date": D(-500), "expiry_date": D(230), "status": "valid"},
        {"site_code": "ACME-MTY", "part_number": "GSK-100", "evidence_type": "PPAP", "reference": "PPAP-GSK100-C", "revision": "C", "issued_date": D(-300), "status": "valid"},
        {"site_code": "NORTH-AKR", "part_number": "GSK-100", "evidence_type": "PPAP", "reference": "PPAP-GSK100-C-N", "revision": "C", "issued_date": D(-120), "status": "valid"},
        {"site_code": "NORTH-AKR", "evidence_type": "ISO9001", "reference": "ISO-77812", "issued_date": D(-400), "expiry_date": D(330), "status": "valid"},
        {"site_code": "FLOW-IND", "evidence_type": "ISO9001", "reference": "ISO-55120", "issued_date": D(-1075), "expiry_date": D(20), "status": "valid"},
        {"site_code": "FLOW-IND", "part_number": "VLV-400", "evidence_type": "PPAP", "reference": "PPAP-VLV400-A", "revision": "A", "issued_date": D(-200), "status": "valid"},
        {"site_code": "SENS-PEN", "evidence_type": "IATF16949", "reference": "IATF-2201-MY", "issued_date": D(-1100), "expiry_date": D(-5), "status": "expired"},
        {"site_code": "OMNI-SJC", "part_number": "SEN-300", "evidence_type": "FAI", "reference": "FAI-SEN300-D-DRAFT", "revision": "D", "status": "pending"},
    ])

    # lot-level holds: stock on site that cannot be used until released
    add("lots", "lots.csv", [
        {"part_number": "GSK-100", "plant_code": "PLT-A", "lot_number": "L-2611-07", "qty": 150, "status": "quarantine",
         "hold_reason": "Dimensional re-check", "expected_release_date": D(4), "as_of": D(0)},
        {"part_number": "VLV-400", "plant_code": "PLT-A", "lot_number": "V-1188", "qty": 120, "status": "hold",
         "hold_reason": "Certificate of conformance missing", "expected_release_date": D(3), "as_of": D(0)},
        {"part_number": "SEN-300", "plant_code": "PLT-B", "lot_number": "S-0442", "qty": 40, "status": "quarantine",
         "hold_reason": "Supplier 8D open", "as_of": D(0)},
    ])
    # supplier calendars: year-end shutdowns
    ye = date(t.year, 12, 24) if t <= date(t.year, 12, 24) else date(t.year + 1, 12, 24)
    add("site_closures", "site_closures.csv", [
        {"site_code": "FLOW-IND", "start_date": ye.isoformat(), "end_date": (ye + timedelta(days=8)).isoformat(),
         "reason": "Year-end shutdown"},
        {"site_code": "SEAL-QRO", "start_date": ye.isoformat(), "end_date": (ye + timedelta(days=8)).isoformat(),
         "reason": "Year-end shutdown"},
        {"site_code": "NORTH-AKR", "start_date": (ye + timedelta(days=1)).isoformat(),
         "end_date": (ye + timedelta(days=1)).isoformat(), "reason": "Holiday"},
    ])

    # second snapshot: PO-7710 moved Monday -> Friday; GSK-100@B demand pulled in
    po_v2 = [dict(r) for r in po_v1]
    for r in po_v2:
        if r["po_number"] == "PO-7710":
            r["commit_date"] = (m + timedelta(days=4)).isoformat()
    add("po_lines", "po_lines_v2.csv", po_v2)
    demand_v2 = [dict(r) for r in demand]
    for r in demand_v2:
        if r["part_number"] == "GSK-100" and r["plant_code"] == "PLT-B" and r["demand_date"] in (D(3), D(4), D(5)):
            r["qty"] = r["firm_qty"] = 160  # a customer order pulled in: firm
    add("demand", "demand_v2.csv", demand_v2)

    # ---- the wider chain (Batch 6): finished products, one-level BOM, tier-2 suppliers.
    # Build rates x quantity per match the part demand above, so shortages split realistically.
    add("products", "products.csv", [
        {"product_code": "ENG-V6", "name": "V6 engine assembly", "customer": "Northway Motors", "plant_code": "PLT-A",
         "build_per_day": 50, "price_per_unit": 3200, "margin_pct": 18},
        {"product_code": "PMP-20", "name": "Water pump module", "customer": "Agri-Tek Equipment", "plant_code": "PLT-A",
         "build_per_day": 50, "price_per_unit": 450, "margin_pct": 31},
        {"product_code": "ENG-I4", "name": "I4 engine assembly", "customer": "Northway Motors", "plant_code": "PLT-B",
         "build_per_day": 30, "price_per_unit": 2600, "margin_pct": 16},
        {"product_code": "CLR-KIT", "name": "Marine cooling kit", "customer": "Coastal Marine", "plant_code": "PLT-B",
         "build_per_day": 20, "price_per_unit": 180, "margin_pct": 38},
    ])
    add("bom", "bom.csv", [
        {"product_code": "ENG-V6", "part_number": "GSK-100", "qty_per": 2},
        {"product_code": "ENG-V6", "part_number": "VLV-400", "qty_per": 1},
        {"product_code": "ENG-V6", "part_number": "BRK-200", "qty_per": 0.5},
        {"product_code": "PMP-20", "part_number": "VLV-400", "qty_per": 1},
        {"product_code": "PMP-20", "part_number": "BRK-200", "qty_per": 0.3},
        {"product_code": "ENG-I4", "part_number": "GSK-100", "qty_per": 2},
        {"product_code": "ENG-I4", "part_number": "SEN-300", "qty_per": 1},
        {"product_code": "ENG-I4", "part_number": "HSE-500", "qty_per": 1},
        {"product_code": "ENG-I4", "part_number": "CLP-600", "qty_per": 4},
        {"product_code": "CLR-KIT", "part_number": "HSE-500", "qty_per": 1},
        {"product_code": "CLR-KIT", "part_number": "CLP-600", "qty_per": 4},
    ])
    T2 = lambda site, code, name, material, city, country, lat, lon, **kw: {  # noqa: E731
        "site_code": site, "tier2_code": code, "tier2_name": name, "material": material, "city": city,
        "country": country, "lat": lat, "lon": lon, **kw}
    GULF = ("GULF-HOU", "Gulf Elastomers", "Elastomer compound", "Houston", "US", 29.7604, -95.3698)
    add("tier2", "tier2.csv", [
        # the hidden risk: all three "independent" gasket sources mix their rubber at one Houston plant
        T2("ACME-MTY", *GULF, part_number="GSK-100", share_pct=100, verified="yes"),
        T2("NORTH-AKR", *GULF, part_number="GSK-100", share_pct=100, verified="yes"),
        T2("SEAL-QRO", *GULF, part_number="GSK-100", share_pct=80, verified="no"),
        T2("FLEX-ELP", *GULF, part_number="HSE-500", share_pct=60, verified="no"),
        T2("ACME-MTY", "AHMSA-MCV", "Monclova Steel", "Steel coil", "Monclova", "MX", 26.9080, -101.4215,
           part_number="BRK-200", share_pct=100, verified="yes"),
        T2("PV-NSH", "TNF-CHA", "Tennessee Foundry", "Valve body castings", "Chattanooga", "US", 35.0456, -85.3097,
           part_number="VLV-400", share_pct=100, verified="yes"),
        T2("FLOW-IND", "OHC-CLE", "Ohio Castings", "Valve body castings", "Cleveland", "US", 41.4993, -81.6944,
           part_number="VLV-400", share_pct=100, verified="yes"),
        # both sensor sources depend on one wafer fab
        T2("SENS-PEN", "FAB-KHH", "Formosa Microdevices", "Pressure sensing die", "Kaohsiung", "TW", 22.6273, 120.3014,
           part_number="SEN-300", share_pct=100, verified="yes"),
        T2("OMNI-SJC", "FAB-KHH", "Formosa Microdevices", "Pressure sensing die", "Kaohsiung", "TW", 22.6273, 120.3014,
           part_number="SEN-300", share_pct=100, verified="no"),
    ])
    _signal_csvs(t, add)
    return files


def _signal_csvs(t: date, add):
    """Batch 8: what outside feeds would drop in. All synthetic, labelled as such in `source`."""
    D = lambda n: (t + timedelta(days=n)).isoformat()  # noqa: E731
    wx, news, credit = "Weather feed (synthetic)", "News feed (synthetic)", "CreditView (synthetic)"
    add("alerts", "alerts.csv", [
        {"ref": "WX-HOU-01", "kind": "weather", "title": "Hurricane watch: storm forecast to reach the Houston area",
         "source": wx, "lat": 29.76, "lon": -95.37, "radius_km": 150, "severity": "high", "starts_on": D(2),
         "expected_days": 6},
        {"ref": "FL-PEN-02", "kind": "flood", "title": "Monsoon flooding in the Penang industrial zone", "source": news,
         "lat": 5.36, "lon": 100.31, "radius_km": 40, "severity": "medium", "starts_on": D(0), "expected_days": 5},
        {"ref": "ST-QRO-03", "kind": "strike", "title": "Truckers' strike blocks highway 57 near Querétaro",
         "source": news, "lat": 20.6, "lon": -100.4, "radius_km": 60, "severity": "medium", "starts_on": D(1),
         "expected_days": 4},
        {"ref": "WX-TW-04", "kind": "weather", "title": "Typhoon warning across Taiwan", "source": wx,
         "country": "TW", "severity": "high", "starts_on": D(3), "expected_days": 3},
        {"ref": "FR-RTM-05", "kind": "fire", "title": "Warehouse fire at the Port of Rotterdam", "source": news,
         "lat": 51.95, "lon": 4.14, "radius_km": 50, "severity": "low", "starts_on": D(-1), "expected_days": 2},
    ])
    F = lambda code, days_ago, rating, pd, **kw: {"supplier_code": code, "as_of": D(-days_ago), "source": credit,  # noqa: E731
                                                  "rating": rating, "default_prob_pct": pd, **kw}
    add("financials", "financials.csv", [
        F("ACME", 200, "BB", 1.2), F("ACME", 20, "B+", 2.6, notes="Downgraded after losing a major customer"),
        F("SENSX", 180, "B", 3.0),
        F("SENSX", 10, "CCC+", 6.4, going_concern="yes", notes="Auditor's going-concern note in the annual report"),
        F("NORTH", 30, "BBB", 0.4), F("PRECV", 60, "A-", 0.1), F("SEALTEC", 40, "BB-", 1.8),
        F("OMNI", 15, "", 4.5, notes="Start-up: no agency rating, model-based estimate"),
    ])
    C = lambda c, days_ago, overall, political, tariff, notes="": {"country": c, "as_of": D(-days_ago),  # noqa: E731
                                                                   "overall": overall, "political": political,
                                                                   "tariff_pct": tariff, "sanctions": "no", "notes": notes}
    add("country_risk", "country_risk.csv", [
        C("MX", 120, 3, 3, 0), C("MX", 5, 3, 3, 10, "Proposed 10% tariff on auto parts imported from MX"),
        C("MY", 60, 2, 2, 0), C("US", 60, 1, 1, 0), C("TW", 60, 3, 4, 0, "Cross-strait tension"),
    ])
    # weekly prices for six months: EPDM up ~20% in the last quarter, steel ~10%, copper flat, nylon down
    shape = {"EPDM rubber": ("USD/kg", 2.40, 2.45, 2.95), "Steel HRC": ("USD/t", 760, 765, 840),
             "Copper": ("USD/t", 9100, 9150, 9300), "Nylon PA66": ("USD/kg", 3.10, 3.12, 2.95)}
    prices = []
    for name, (unit, start, mid, end) in shape.items():
        for k in range(26):  # k=0 is 25 weeks ago; the last 13 weeks carry the move
            w = k / 12 if k <= 12 else (k - 12) / 13
            price = start + (mid - start) * w if k <= 12 else mid + (end - mid) * w
            prices.append({"commodity": name, "as_of": D(-7 * (25 - k)), "price": round(price, 2), "unit": unit})
    add("commodity_prices", "commodity_prices.csv", prices)
    add("part_commodities", "part_commodities.csv", [
        {"part_number": "GSK-100", "commodity": "EPDM rubber", "qty_per_unit": 0.12, "passthrough_pct": 100},
        {"part_number": "HSE-500", "commodity": "EPDM rubber", "qty_per_unit": 0.45, "passthrough_pct": 80},
        {"part_number": "BRK-200", "commodity": "Steel HRC", "qty_per_unit": 0.0012, "passthrough_pct": 100},
        {"part_number": "VLV-400", "commodity": "Steel HRC", "qty_per_unit": 0.0009, "passthrough_pct": 100},
        {"part_number": "VLV-400", "commodity": "Nylon PA66", "qty_per_unit": 0.15, "passthrough_pct": 100},
        {"part_number": "CLP-600", "commodity": "Steel HRC", "qty_per_unit": 0.00004, "passthrough_pct": 100},
        {"part_number": "SEN-300", "commodity": "Copper", "qty_per_unit": 0.00003, "passthrough_pct": 50},
    ])


def reset(engine):
    """Wipe the demo database (audit log included) and rebuild it through the migrations."""
    from . import migrate
    migrate.drop_everything(engine)
    migrate.upgrade(engine)


def seed(db: Session, write_samples: bool = True) -> dict:
    t = today()
    for u in USERS:
        db.add(User(username=u[0], display_name=u[1], role=u[2], title=u[3]))
    db.commit()
    files = build_csvs(t)
    if write_samples:
        (SAMPLES / "demo").mkdir(parents=True, exist_ok=True)
        (SAMPLES / "templates").mkdir(parents=True, exist_ok=True)
        for entity in importer.TEMPLATES:
            (SAMPLES / "templates" / f"{entity}.csv").write_text(importer.template_csv(entity))
    loaded = []
    yesterday_done = False
    for i, (entity, fname, content) in enumerate(files, start=1):
        if fname.endswith("_v2.csv") and not yesterday_done:
            _snapshot_as_yesterday(db)  # the queue as it stood before this morning's PO/demand files
            yesterday_done = True
        if write_samples:
            (SAMPLES / "demo" / f"{i:02d}_{fname}").write_text(content)
        res = importer.preview(db, entity, content, fname, "seed")
        batch = db.get(ImportBatch, res["batch_id"])
        summary = importer.commit(db, batch, "seed")
        db.commit()
        if summary["applied"]["error"]:
            raise RuntimeError(f"seed import {fname} had errors: {summary['errors']}")
        loaded.append((fname, summary["applied"]))

    # Part GSK-100 accepts boxes of 50
    gsk = db.scalars(select(Part).where(Part.part_number == "GSK-100")).one()
    gsk.uom_conversions = {"BOX": 50}
    # verified inputs on sources
    for src in db.scalars(select(ApprovedSource)).all():
        if src.site.code == "NORTH-AKR":
            src.verified_fields = ["activation_days", "production_days", "transit_days", "tooling_status"]
        elif src.site.code == "FLOW-IND":
            src.verified_fields = ["activation_days", "transit_days"]
        elif src.role == "primary":
            src.verified_fields = ["production_days", "transit_days", "tooling_status"]

    def by(model, field, v):
        return db.scalars(select(model).where(getattr(model, field) == v)).one()

    pool = by(CapacityPool, "code", "NORTH-GSK")
    plant_b = by(Plant, "code", "PLT-B")
    alt_b = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == gsk.id,
                                                    ApprovedSource.plant_id == plant_b.id,
                                                    ApprovedSource.role == "alternate")).one()
    db.add(Decision(part_id=gsk.id, plant_id=plant_b.id, option="buffer_build", source_id=alt_b.id,
                    capacity_pool_id=pool.id, allocated_qty=200, estimated_cost=200 * 1.35 + 260,
                    rationale="Build 200-unit safety buffer at Juarez ahead of Sealtec line changeover.",
                    owner="raj.planner", due_date=t + timedelta(days=10), status="approved",
                    proposed_by="raj.planner", approved_by="pat.approver", approved_at=utcnow()))

    sup = {s.code: s for s in db.scalars(select(Supplier))}
    site = {s.code: s for s in db.scalars(select(SupplierSite))}
    dims = lambda **kw: {k: {"score": v[0], "confidence": v[1], "evidence": v[2]} for k, v in kw.items()}  # noqa

    def assess(code, site_code, days_ago, d, risk, conf, summary, reason=None):
        sug = EV.suggest_risk(d)
        on = t - timedelta(days=days_ago)
        db.add(Assessment(supplier_id=sup[code].id, site_id=site[site_code].id, assessed_on=on, dimensions=d,
                          assessed_risk=risk, evidence_confidence=conf, assessor="quinn.sqe", summary=summary,
                          suggested_risk=sug["suggested_risk"], risk_score=sug["score"], override_reason=reason,
                          next_review_due=EV.policy_review_due(on, risk)))

    assess("ACME", "ACME-MTY", 40, dims(operational=(3, "high", "OTD 86% (90d)"), quality=(3, "high", "DPM ~1,600"),
                                        concentration=(4, "high", "Sole source for BRK-200; primary for GSK-100@PLT-A"),
                                        financial=(2, "medium", "D&B report Q3"), compliance=(2, "high", "IATF valid"),
                                        cybersecurity=(3, "low", "Questionnaire not returned"),
                                        continuity=(4, "medium", "Single furnace line; no documented BCP")),
           "high", "medium", "Concentration and continuity drive risk; BCP review requested.")
    assess("NORTH", "NORTH-AKR", 75, dims(operational=(1, "high", "OTD 95%"), quality=(1, "high", "DPM ~400"),
                                          concentration=(2, "medium", "Shared capacity pool across 2 plants"),
                                          financial=(2, "medium", "Private; credit check OK"),
                                          compliance=(1, "high", "ISO9001 valid"), cybersecurity=(2, "medium", "Self-attested"),
                                          continuity=(2, "medium", "Second line at Toledo (not qualified)")),
           "low", "medium", "Good alternate.")
    assess("OMNI", "OMNI-SJC", 12, dims(operational=(3, "low", "No delivery history"), quality=(3, "low", "FAI pending"),
                                        concentration=(1, "low", "n/a"), financial=(4, "low", "Start-up, limited data"),
                                        compliance=(3, "low", "No certifications on file"),
                                        cybersecurity=(3, "low", "Unknown"), continuity=(3, "low", "Unknown")),
           "medium", "low", "Candidate alternate for SEN-300; evidence thin.")
    # Reassessment due in about two weeks (medium risk: yearly).
    assess("PRECV", "PV-NSH", 350, dims(operational=(2, "high", "OTD 93%"), quality=(2, "high", "DPM ~300"),
                                        concentration=(3, "high", "Primary for VLV-400; FLOW-IND qualified backup"),
                                        financial=(2, "medium", "Public filings"), compliance=(2, "high", "ISO9001 valid"),
                                        cybersecurity=(3, "low", "Not assessed"), continuity=(3, "medium", "One plant")),
           "medium", "medium", "Stable; backup qualified.")
    # Overridden upward, and overdue: critical suppliers are reassessed every 90 days.
    assess("SENSX", "SENS-PEN", 100, dims(operational=(4, "high", "OTD 70%"), quality=(4, "high", "DPM ~2,500"),
                                          concentration=(4, "high", "Sole source for SEN-300"),
                                          financial=(3, "medium", "Thin margins"),
                                          compliance=(5, "high", "IATF 16949 lapsed"),
                                          cybersecurity=(3, "low", "Unknown"), continuity=(3, "medium", "One line")),
           "critical", "medium", "Sole source with lapsed certification and poor delivery.",
           reason="Sole source for SEN-300 with a lapsed IATF certificate and an open customer escalation; "
                  "any disruption stops PLT-B.")
    db.add(SupplierStatusDecision(supplier_id=sup["OMNI"].id, site_id=site["OMNI-SJC"].id,
                                  part_id=db.scalars(select(Part).where(Part.part_number == "SEN-300")).one().id,
                                  decision="restricted", scope="SEN-300 at PLT-B only; prototype quantities",
                                  effective_from=t - timedelta(days=10), effective_to=t + timedelta(days=80),
                                  rationale="Conditional until FAI and ISO evidence are received.",
                                  decided_by="pat.approver"))
    sup["OMNI"].status = "restricted"
    db.add(Action(supplier_id=sup["ACME"].id, site_id=site["ACME-MTY"].id, title="Obtain business continuity plan",
                  owner="quinn.sqe", due_date=t + timedelta(days=14), source="manual", created_by="quinn.sqe",
                  created_at=utcnow()))
    # Buyer's on-time tolerance for Acme: up to 3 days early or 1 day late counts as on time.
    sup["ACME"].otd_early_days, sup["ACME"].otd_late_days = 3, 1
    _seed_corrective_actions(db, t, sup, site)
    _seed_past_incident(db, t, site)
    _seed_supplier_contacts(db, t, sup)
    _seed_past_decisions(db, t)
    # Certificate renewals, reassessments, first assessments and corrective-action stages are created
    # by queue.refresh below.
    db.commit()
    queue.refresh(db, "seed", "seed")
    # The first data load ran before the assessments above existed, so it opened (and this refresh
    # closed) "first assessment" actions for suppliers that are assessed. Drop that seeding artefact.
    db.execute(delete(Action).where(Action.created_by == "system", Action.status == "done"))
    db.commit()
    _seed_workflow(db)
    _seed_exec_history(db, t)
    if write_samples:  # files on disk: the dev demo only, never the tests
        _seed_integrations(db, t)
        _seed_team(db, t)
    return {"today": t.isoformat(), "loaded": loaded}


def _seed_corrective_actions(db: Session, t: date, sup: dict, site: dict):
    """Two supplier corrective actions in flight: Sensorix overdue on root cause, Acme waiting for verification."""
    part = {p.part_number: p for p in db.scalars(select(Part))}

    def car(n, code, site_code, pn, title, problem, severity, issued_days_ago, stage, due, events, **fields):
        c = CorrectiveAction(number=f"SCAR-{n:04d}", title=title, problem=problem, severity=severity,
                             supplier_id=sup[code].id, site_id=site[site_code].id, part_id=part[pn].id,
                             owner="quinn.sqe", issued_on=t - timedelta(days=issued_days_ago), stage=stage,
                             stage_due=due, created_by="quinn.sqe", **fields)
        db.add(c)
        db.flush()
        for days_ago, kind, st, note in events:
            db.add(CorrectiveActionEvent(car_id=c.id, at=datetime.combine(t - timedelta(days=days_ago), time(10, 0)),
                                         username="quinn.sqe", kind=kind, stage=st, note=note))

    car(1, "SENSX", "SENS-PEN", "SEN-300", "Sensor output drifts above 85 °C",
        "PLT-B line test rejects 2.5% of SEN-300 for output drift at temperature. Customer escalation from "
        "Northway Motors.", "major", 20, "root_cause", t - timedelta(days=6),
        [(20, "issued", "containment", "Issued to SENS-PEN (quality manager)"),
         (18, "accepted", "containment", "Supplier sorting finished goods at 100% hot test; certified lots marked.")],
        supplier_contact="Quality manager, Penang", containment_response=
        "100% hot test on finished goods and WIP; certified lots marked with a green label.")
    implemented = t - timedelta(days=40)
    car(2, "ACME", "ACME-MTY", "GSK-100", "Gasket flash on the sealing bead",
        "Receiving inspection found flash on the sealing bead of GSK-100 (DPM ~1,600).", "minor", 75,
        "verification", implemented + timedelta(days=60),
        [(75, "issued", "containment", "Issued to ACME-MTY"),
         (73, "accepted", "containment", "Deflashing added at final inspection."),
         (60, "accepted", "root_cause", "Worn trim die on press 4; die change interval not defined."),
         (40, "accepted", "implementation", "Die replaced; preventive change every 50k cycles.")],
        supplier_contact="Plant quality, Monterrey",
        containment_response="Deflashing and 100% visual check of the sealing bead at final inspection.",
        root_cause="Worn trim die on press 4; the die change interval was never defined.",
        corrective_action="Replace the trim die; add bead-flash check to the first-piece approval.",
        preventive_action="Die change every 50,000 cycles in the PM system; same rule on presses 2 and 3.",
        implemented_on=implemented)


PAST_DAYS = 42  # the tornado at Precision Valve started six weeks ago


def _shift_dates(o, days: int):
    """Move every ISO date in a frozen scenario by `days` (the scenario was frozen as if it started today)."""
    if isinstance(o, dict):
        return {(_shift_dates(k, days) if isinstance(k, str) else k): _shift_dates(v, days) for k, v in o.items()}
    if isinstance(o, list):
        return [_shift_dates(v, days) for v in o]
    if isinstance(o, str) and len(o) == 10 and o[4] == "-" and o[7] == "-":
        try:
            return (date.fromisoformat(o) + timedelta(days=days)).isoformat()
        except ValueError:
            return o
    return o


def _seed_past_incident(db: Session, t: date, site: dict):
    """A closed incident to replay: a tornado stopped PV-NSH, the team brought in FLOW-IND, and the
    plant restarted six days later than the supplier first said."""
    start = t - timedelta(days=PAST_DAYS)
    at = lambda days, hh, mm=0: datetime.combine(start + timedelta(days=days), time(hh, mm))  # noqa: E731
    vlv = db.scalars(select(Part).where(Part.part_number == "VLV-400")).one()
    plant_a = db.scalars(select(Plant).where(Plant.code == "PLT-A")).one()
    alt = db.scalars(select(ApprovedSource).where(ApprovedSource.part_id == vlv.id, ApprovedSource.plant_id == plant_a.id,
                                                  ApprovedSource.role != "primary")).one()
    # freeze the scenario as if the tornado hit today, then move every date back: stock, demand and POs
    # are the demo's own, so the replay is consistent with the rest of the data
    inc = Incident(site_id=site["PV-NSH"].id, title="Tornado damage at Precision Valve, Nashville",
                   start_date=t, expected_restart_date=t + timedelta(days=8), restart_to_ship_days=2,
                   incident_type="site_outage", created_by="ana.buyer", created_at=at(0, 8, 30),
                   notes="Roof damage to the machining hall. Supplier first estimated 8 days to restart.")
    db.add(inc)
    db.flush()
    req = {"horizon_days": 28, "start_date": t.isoformat(), "reschedule_blocked_to_recovery": True,
           "responses": [{"type": "alternate", "source_id": alt.id, "qty": 1000}]}
    frozen = _shift_dates(S.freeze_outage_scenario(db, inc, vlv.id, plant_a.id, req), -PAST_DAYS)
    results = S.compute_outage_scenario(frozen)
    inc.start_date, inc.expected_restart_date = start, start + timedelta(days=8)
    inc.actual_restart_date = start + timedelta(days=14)
    inc.status, inc.closed_at = "closed", at(20, 16)
    sc = Scenario(incident_id=inc.id, part_id=vlv.id, plant_id=plant_a.id, request=_shift_dates(req, -PAST_DAYS),
                  frozen_inputs=frozen, results=results, created_by="ana.buyer", created_at=at(0, 11, 15))
    db.add(sc)
    db.flush()
    r0 = results["responses"][0]
    db.add(Decision(incident_id=inc.id, scenario_id=sc.id, part_id=vlv.id, plant_id=plant_a.id,
                    option="alternate_source", source_id=alt.id, allocated_qty=r0["usable_qty"],
                    estimated_cost=r0["cost_total"], owner="ana.buyer", due_date=start + timedelta(days=2),
                    rationale="Activate FLOW-IND for the valve body while Nashville rebuilds the machining hall.",
                    status="verified", proposed_by="ana.buyer", created_at=at(0, 14),
                    approved_by="pat.approver", approved_at=at(1, 17, 30),
                    completed_at=at(3, 10), completion_note="FLOW-IND PO placed; first lot shipped.",
                    verified_by="pat.approver", verified_at=at(20, 15),
                    verification_note="Line kept running on reduced build; Nashville back in production.",
                    details={"response_key": "r0", "type": "alternate", "label": r0["label"],
                             "arrival_date": r0.get("arrival_date"), "usable_qty": r0["usable_qty"]}))


CONTACTS = {  # synthetic: .example addresses never deliver
    "ACME": ("Luis Garza", "orders@acme-seals.example"), "NORTH": ("Dana Kim", "sales@northline.example"),
    "SEALTEC": ("Rosa Medina", "customer.service@sealtec.example"), "PRECV": ("Tom Hale", "orders@precisionvalve.example"),
    "FLOW": ("Priya Nair", "sales@flowcore.example"), "FLEX": ("Ben Ortiz", "orders@flexline.example"),
    "SENSX": ("Mei Lin Tan", "logistics@sensorix.example"), "OMNI": ("Alex Rivera", "hello@omnisensors.example"),
}


def _seed_supplier_contacts(db: Session, t: date, sup: dict):
    """Supplier contacts, two earlier reminders to Sensorix about a PO it never confirmed (today's refresh
    sends the third and escalates it to the buyer), an overdue survey at Sensorix and an answered one from Northline."""
    # the first data load ran the queue (and today's chasing) before contacts existed: drop that artefact
    db.execute(delete(ChaseMessage))
    for code, (name, email) in CONTACTS.items():
        if code in sup:
            sup[code].contact_name, sup[code].contact_email = name, email
    sx = sup["SENSX"]
    po = db.scalars(select(POLine).where(POLine.po_number == "PO-8800", POLine.line_number == 1)).one()
    for n, days in enumerate((6, 3)):
        item = {"key": f"po:{po.id}:confirm", "kind": "confirm", "po_line_id": po.id, "ref": "PO-8800/1",
                "detail": f"{po.qty:g} {po.uom} of SEN-300 for {po.plant.name}, ordered {po.order_date.isoformat()}: please confirm",
                "buyer": po.buyer, "count": n, "last_chased": (t - timedelta(days=days + 3)).isoformat() if n else None}
        d = t - timedelta(days=days)
        db.add(ChaseMessage(supplier_id=sx.id, chase_date=d, to_email=sx.contact_email,
                            subject=f"{sx.name}: 1 item waiting for your answer", body=PT._body(sx, [item]),
                            items=[item], status="written", written_path=f"outbox/chase/{d.isoformat()}/SENSX.eml",
                            written_at=datetime.combine(d, time(6, 5)), created_at=datetime.combine(d, time(6, 0))))
    db.add(Survey(supplier_id=sx.id, title=PT.SURVEY_TITLE, status="sent", sent_by="quinn.sqe",
                  sent_at=datetime.combine(t - timedelta(days=20), time(9, 0)), due_date=t - timedelta(days=6), review_note=""))
    north = sup["NORTH"]
    parts = PT.survey_parts(db, north.id)
    db.add(Survey(supplier_id=north.id, title=PT.SURVEY_TITLE, status="answered", sent_by="ana.buyer",
                  sent_at=datetime.combine(t - timedelta(days=12), time(9, 0)), due_date=t + timedelta(days=2),
                  answered_at=datetime.combine(t - timedelta(days=2), time(15, 40)), review_note="",
                  answers={"parts": [{"source_id": p["source_id"], "capacity_per_week": 400, "utilisation_pct": 85,
                                      "lead_time_days": 12} for p in parts],
                           "bcp": {"has_plan": True, "last_tested": (t - timedelta(days=200)).isoformat(),
                                   "alternate_site": "Toledo line 2 (not yet qualified for your parts)"},
                           "sub_suppliers": [{"name": "Gulf Elastomers", "city": "Houston", "country": "US",
                                              "material": "Elastomer compound"},
                                             {"name": "Lakeshore Polymers", "city": "Cleveland", "country": "US",
                                              "material": "EPDM pellets"}],
                           "risks": "Single compound mixer; a second one is budgeted for next year."}))
    db.flush()


def _snapshot_as_yesterday(db: Session):
    """Run the queue on the first data load and date it 06:00 yesterday, so the demo
    opens with genuine 'new since yesterday' / 'got worse' changes from the v2 files."""
    queue.refresh(db, "seed", "seed")
    y = datetime.combine(today() - timedelta(days=1), time(6, 0))
    for it in db.scalars(select(ExceptionItem)):
        it.first_seen_at = it.last_seen_at = it.status_changed_at = y
    for ev in db.scalars(select(ExceptionEvent)):
        ev.at = y
    run = queue.last_run(db)
    run.ran_at, run.as_of = y, y.date()
    # its leadership figures are incomplete (products and prices load later): not part of the trend
    db.execute(delete(ExecSnapshot))
    db.commit()


def _seed_workflow(db: Session):
    """A little realistic history: one item acknowledged, one snoozed, one commented."""
    users = {u.username: u for u in db.scalars(select(User))}
    items = queue.list_items(db, "active")

    def first(pred):
        return next((db.get(ExceptionItem, e["item_id"]) for e in items if pred(e)), None)

    late = first(lambda e: e["type"] == "po_late")
    if late:
        queue.act(db, late, users["ana.buyer"], "acknowledge", "Chasing supplier for a new ship date.")
        queue.act(db, late, users["ana.buyer"], "comment", "Supplier says truck leaves Monday; awaiting ASN.")
    low = first(lambda e: e["type"] == "sourcing_incomplete")
    if low:
        queue.act(db, low, users["quinn.sqe"], "snooze", "Waiting for the supplier's capacity survey.",
                  until=today() + timedelta(days=3))


def _seed_past_decisions(db: Session, t: date):
    """Two earlier decisions whose windows have ended, with the stock counts that judge them: an
    expedite at Monterrey for brackets that kept PLT-A supplied, and an extra gasket order that came
    too late (PLT-A counted no usable gaskets on day t-20)."""
    part = {p.part_number: p for p in db.scalars(select(Part))}
    plant = {p.code: p for p in db.scalars(select(Plant))}
    a = plant["PLT-A"]
    when = lambda days, hh=10: datetime.combine(t - timedelta(days=days), time(hh, 0))  # noqa: E731
    for pn, days, qty in (("BRK-200", 35, 180), ("BRK-200", 28, 95), ("BRK-200", 21, 140),
                          ("GSK-100", 27, 210), ("GSK-100", 20, 0), ("GSK-100", 14, 380)):
        db.add(InventorySnapshot(part_id=part[pn].id, plant_id=a.id, as_of=t - timedelta(days=days), usable_qty=qty,
                                 quarantined_qty=0, imported_at=when(days, 6)))
    db.add(Decision(part_id=part["BRK-200"].id, plant_id=a.id, option="expedite", allocated_qty=400,
                    estimated_cost=650, owner="ana.buyer", due_date=t - timedelta(days=33),
                    rationale="Air-freight the next 400 brackets from Monterrey to cover the press outage week.",
                    status="verified", proposed_by="ana.buyer", created_at=when(41, 9),
                    approved_by="pat.approver", approved_at=when(40, 15), completed_at=when(36, 11),
                    completion_note="Brackets flown in; received at PLT-A.", verified_by="pat.approver",
                    verified_at=when(18, 9), verification_note="No line stoppage at PLT-A.",
                    details={"label": "Expedite 400 brackets by air"}))
    db.add(Decision(part_id=part["GSK-100"].id, plant_id=a.id, option="expedite", allocated_qty=300,
                    estimated_cost=1200, owner="raj.planner", due_date=t - timedelta(days=26),
                    rationale="Pull in 300 gaskets from Northline to bridge the Sealtec changeover.",
                    status="verified", proposed_by="raj.planner", created_at=when(31, 9),
                    approved_by="pat.approver", approved_at=when(30, 16), completed_at=when(22, 10),
                    completion_note="Northline shipped four days later than promised.", verified_by="pat.approver",
                    verified_at=when(12, 9), verification_note="PLT-A ran out for a day before the gaskets arrived.",
                    details={"label": "Pull in 300 gaskets from Northline"}))
    db.flush()


# revenue at risk in the weeks before the demo started, as a share of today's (synthetic history)
HISTORY_SHAPE = [0.35, 0.42, 0.31, 0.46, 0.5, 0.44, 0.56, 0.61, 0.52, 0.66, 0.58, 0.74]


def _seed_exec_history(db: Session, t: date):
    """Twelve weeks of sample leadership figures before the first data load, shaped from today's real
    figures and marked source="seed", so the trend chart and last month's report have something to show."""
    now = db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of == t)).one()
    f = now.figures
    for k, share in enumerate(reversed(HISTORY_SHAPE), start=1):
        d = t - timedelta(days=7 * k)
        if db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of == d)).first():
            continue
        scale = lambda key, n=0: round((f.get(key) or 0) * share, n)  # noqa: E731
        risks = [{**r, "revenue_at_risk": round((r["revenue_at_risk"] or 0) * share, 2),
                  "units_short": round((r["units_short"] or 0) * share, 1),
                  "shortage_date": (date.fromisoformat(r["shortage_date"]) - timedelta(days=7 * k)).isoformat()
                  if r.get("shortage_date") else None, "plan": None}
                 for r in now.top_risks if share >= 0.45]
        figs = {**f, "revenue_at_risk": scale("revenue_at_risk", 2), "finished_units_short": scale("finished_units_short", 1),
                "parts_short": max(1, round((f.get("parts_short") or 0) * share + 0.4)),
                "parts_short_critical": max(0, round((f.get("parts_short_critical") or 0) * share)),
                "single_source_revenue_per_day": round((f.get("single_source_revenue_per_day") or 0) * (0.8 + share / 5), 2),
                "commodity_cost_per_day": round((f.get("commodity_cost_per_day") or 0) * share, 2),
                "suppliers_high_risk": max(0, (f.get("suppliers_high_risk") or 0) - (1 if k > 6 else 0)),
                "exceptions_high": max(1, round((f.get("exceptions_high") or 0) * (0.5 + share / 2))),
                "incidents_open": 1 if 3 <= k <= 6 else 0, "actions_overdue": max(0, (f.get("actions_overdue") or 0) - k // 4),
                "decisions_awaiting": k % 2, "response_spend_30d": round(900 + 300 * (k % 3), 2)}
        db.add(ExecSnapshot(as_of=d, figures=figs, top_risks=risks[:len(risks) if share >= 0.45 else 0],
                            source="seed", created_at=datetime.combine(d, time(6, 0))))
    db.commit()



def _seed_integrations(db: Session, t: date):
    """A stand-in for the ERP: a SQLite copy of SAP-style open purchase order lines in
    backend/erp_demo/erp.sqlite (one delivery pushed out 6 days since the last import), and the
    morning stock file as Excel in backend/inbox/erp/stock/. Two connections read them on a schedule;
    the last two nights' runs are recorded. Plus an example API key (its secret is not kept)."""
    import sqlite3
    from . import integrations as IG
    from .models import ApiKey, ConnectionRun, DataConnection, POLine
    from .xlsx import workbook

    pos = db.scalars(select(POLine).order_by(POLine.po_number, POLine.line_number)).all()
    moved = next((p for p in sorted(pos, key=lambda p: (p.commit_date or t)) if p.part.part_number == "VLV-400"
                  and p.status == "open" and p.commit_date and p.commit_date >= t), None)
    IG.DEMO_ERP.parent.mkdir(parents=True, exist_ok=True)
    if IG.DEMO_ERP.exists():
        IG.DEMO_ERP.unlink()
    con = sqlite3.connect(IG.DEMO_ERP)
    con.execute("""create table ZPO_OPEN_LINES (EBELN text, EBELP integer, MATNR text, WERKS text, LIFNR_SITE text,
                   MENGE real, MEINS text, BEDAT text, EINDT text, UZEIT text, CONFIRMED integer, IN_TRANSIT integer,
                   STATUS text, EKGRP text)""")
    for p in pos:
        eindt = p.commit_date + timedelta(days=6) if p is moved else p.commit_date
        con.execute("insert into ZPO_OPEN_LINES values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (p.po_number, p.line_number, p.part.part_number, p.plant.code, p.site.code, p.qty, p.uom,
                     p.order_date.isoformat() if p.order_date else None, eindt.isoformat() if eindt else None,
                     p.arrival_time.strftime("%H:%M") if p.arrival_time else None, 1 if p.confirmed else 0,
                     1 if p.in_transit else 0, p.status, p.buyer))
    con.commit()
    con.close()

    stock_dir = IG.import_root() / "erp" / "stock"
    stock_dir.mkdir(parents=True, exist_ok=True)
    for old in stock_dir.glob("stock_*.xlsx"):
        old.unlink()
    inv = {}
    for s_ in db.scalars(select(InventorySnapshot).order_by(InventorySnapshot.as_of)):
        inv[(s_.part_id, s_.plant_id)] = s_  # latest per part and plant
    part = {p.id: p.part_number for p in db.scalars(select(Part))}
    plant = {p.id: p.code for p in db.scalars(select(Plant))}
    rows = [[part[s_.part_id], plant[s_.plant_id], s_.as_of, s_.usable_qty, s_.quarantined_qty]
            for s_ in sorted(inv.values(), key=lambda x: (part[x.part_id], plant[x.plant_id]))]
    (stock_dir / f"stock_{t:%Y%m%d}.xlsx").write_bytes(workbook([{
        "name": "inventory", "columns": ["part_number", "plant_code", {"name": "as_of", "type": "date"},
                                         {"name": "usable_qty", "type": "number"},
                                         {"name": "quarantined_qty", "type": "number"}], "rows": rows}]))

    query = ("select EBELN as po_number, EBELP as line_number, MATNR as part_number, WERKS as plant_code,\n"
             "       LIFNR_SITE as site_code, MENGE as qty, MEINS as uom, BEDAT as order_date,\n"
             "       EINDT as commit_date, UZEIT as arrival_time, CONFIRMED as confirmed,\n"
             "       IN_TRANSIT as in_transit, STATUS as status, EKGRP as buyer\n"
             "from ZPO_OPEN_LINES")
    conns = [DataConnection(name="SAP open purchase orders", entity="po_lines", kind="database",
                            config={"url_env": "ERP_DEMO_URL", "query": query}, schedule_time="02:00",
                            on_errors="skip_rows", enabled=True, created_by="pat.approver"),
             DataConnection(name="Morning stock file (Excel)", entity="inventory", kind="folder",
                            config={"folder": "erp/stock", "pattern": "stock_*.xlsx"}, schedule_time="05:30",
                            on_errors="stop", enabled=True, created_by="pat.approver")]
    db.add_all(conns)
    db.flush()
    for c, hh, mm, n in ((conns[0], 2, 0, len(pos)), (conns[1], 5, 30, len(rows))):
        for back in (2, 1):
            d = t - timedelta(days=back)
            start = datetime.combine(d, time(hh, mm)).astimezone(timezone.utc).replace(tzinfo=None)  # stored in UTC
            db.add(ConnectionRun(connection_id=c.id, scheduled_for=d, trigger="schedule", started_by="scheduler",
                                 started_at=start, finished_at=start + timedelta(seconds=4), status="ok",
                                 source="query" if c.kind == "database" else f"stock_{d:%Y%m%d}.xlsx", rows=n,
                                 counts={"create": 0, "update": 0, "unchanged": n, "error": 0},
                                 message=f"0 new, 0 changed, {n} unchanged."))
    k, _secret = IG.create_key(db, "Power BI supply dashboard", 365, "pat.approver")
    k.last_used_at = datetime.combine(t - timedelta(days=1), time(7, 5)).astimezone(timezone.utc).replace(tzinfo=None)
    k.use_count = 214
    db.commit()


def _seed_team(db: Session, t: date):
    """Two decisions waiting for Pat's approval, a short discussion on one with a mention of Pat,
    an after-action note on the Nashville incident, and a saved view for Ana."""
    from . import team as TM
    from .models import Decision, Incident, SavedView
    part = {p.part_number: p for p in db.scalars(select(Part))}
    a = db.scalars(select(Plant).where(Plant.code == "PLT-A")).one()
    at = lambda hours: datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)  # noqa: E731
    vlv = Decision(part_id=part["VLV-400"].id, plant_id=a.id, option="expedite", allocated_qty=150, estimated_cost=2400,
                   owner="ana.buyer", due_date=t + timedelta(days=2), status="proposed", proposed_by="ana.buyer",
                   rationale="Precision Valve pushed the next VLV-400 delivery out 6 days. Ask them to air-ship "
                             "150 valves from the current lot so PLT-A keeps running.",
                   details={"label": "Air-ship 150 valves from Precision Valve"}, created_at=at(5))
    brk = Decision(part_id=part["BRK-200"].id, plant_id=a.id, option="expedite", allocated_qty=200, estimated_cost=520,
                   owner="raj.planner", due_date=t + timedelta(days=4), status="proposed", proposed_by="raj.planner",
                   rationale="Pull the next 200 brackets forward one week to cover the PLT-A build-ahead.",
                   details={"label": "Pull in 200 brackets"}, created_at=at(26))
    db.add_all([vlv, brk])
    db.flush()
    for hours, who, entity, eid, body in (
        (4, "ana.buyer", "decision", vlv.id, "@pat.approver Precision Valve can fly 150 valves out on Thursday if "
                                              "we confirm by tomorrow noon. Freight quote attached to the PO."),
        (3, "raj.planner", "decision", vlv.id, "That covers PLT-A through the 6-day slip. Without it the line stops "
                                               "on the second day."),
        (30, "ana.buyer", "incident", db.scalars(select(Incident.id).order_by(Incident.id)).first(),
         "After-action note: the backup source covered most of the gap. @raj.planner can you add the restart "
         "delay to the planning assumptions?"),
    ):
        c = TM.add_comment(db, entity, eid, body, who)
        c.created_at = at(hours)
        db.flush()
        for n in db.scalars(select(TM.Notification).where(TM.Notification.comment_id == c.id)):
            n.created_at = at(hours)
    db.add(SavedView(username="ana.buyer", page="exceptions", name="My high, PLT-A",
                     params="owner=ana.buyer&plant=PLT-A&severity=high", is_default=False))
    db.commit()

if __name__ == "__main__":
    from .db import init_engine
    eng = init_engine()
    reset(eng)
    from .db import SessionLocal
    with SessionLocal() as s:
        out = seed(s)
    print(f"Seeded demo data for {out['today']}:")
    for f, a in out["loaded"]:
        print(f"  {f:28s} {a}")
