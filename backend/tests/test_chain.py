"""Batch 6: bill of materials and customer impact, tier-2 suppliers, map and region events,
single points of failure."""
from datetime import date

import pytest
from conftest import TODAY

from app import chain as CH


def _part(c, pn):
    return next(p for p in c.get("/api/parts").json() if p["part_number"] == pn)


def _import(c, entity, body, expect_errors=0):
    content = c.get(f"/api/imports/templates/{entity}").text + body
    p = c.post(f"/api/imports/{entity}/preview", json={"filename": f"{entity}.csv", "content": content})
    assert p.status_code == 200, p.text
    p = p.json()
    assert p["counts"].get("error", 0) == expect_errors, p["rows"]
    r = c.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert r.status_code == 200, r.text
    return p


# ------------------------------------------------------------------ pure rules

def test_haversine():
    assert CH.haversine_km(0, 0, 0, 0) == 0
    assert abs(CH.haversine_km(29.7604, -95.3698, 32.7767, -96.7970) - 362) < 5   # Houston - Dallas
    assert abs(CH.haversine_km(0, 179.5, 0, -179.5) - 111) < 1                     # across the date line


# ------------------------------------------------------------------ products and BOM

def test_products_and_bom_seeded(analyst):
    prods = {p["code"]: p for p in analyst.get("/api/products").json()}
    assert set(prods) == {"ENG-V6", "PMP-20", "ENG-I4", "CLR-KIT"}
    v6 = prods["ENG-V6"]
    assert v6["customer"] == "Northway Motors" and v6["revenue_per_day"] == 50 * 3200
    assert {b["part_number"]: b["qty_per"] for b in v6["bom"]} == {"GSK-100": 2, "VLV-400": 1, "BRK-200": 0.5}


def test_shortage_shared_by_usage_and_converted_to_finished_units(client):
    from app import db as dbmod
    with dbmod.SessionLocal() as db:
        from app.models import Part, Plant
        from sqlalchemy import select
        vlv = db.scalars(select(Part).where(Part.part_number == "VLV-400")).one()
        brk = db.scalars(select(Part).where(Part.part_number == "BRK-200")).one()
        a = db.scalars(select(Plant).where(Plant.code == "PLT-A")).one()
        # VLV-400: V6 uses 1 x 50/day, the pump 1 x 50/day -> 50/50
        ds = CH.downstream(db, vlv.id, a.id, 300, TODAY)
        by = {p["code"]: p for p in ds["products"]}
        assert by["ENG-V6"]["finished_units_short"] == 150 and by["PMP-20"]["finished_units_short"] == 150
        assert ds["revenue_at_risk"] == 150 * 3200 + 150 * 450
        assert [c["customer"] for c in ds["customers"]] == ["Northway Motors", "Agri-Tek Equipment"]
        # BRK-200: V6 0.5 x 50 = 25/day, pump 0.3 x 50 = 15/day -> 62.5% / 37.5%; 80 short
        ds = CH.downstream(db, brk.id, a.id, 80, TODAY)
        by = {p["code"]: p for p in ds["products"]}
        assert by["ENG-V6"]["share_pct"] == 62.5 and by["ENG-V6"]["finished_units_short"] == 100   # 50 / 0.5
        assert by["PMP-20"]["finished_units_short"] == 100                                       # 30 / 0.3
        # two parts short for the same product: the larger shortfall, not the sum
        both = CH.combine([CH.downstream(db, vlv.id, a.id, 300, TODAY), ds])
        v6 = next(p for p in both["products"] if p["code"] == "ENG-V6")
        assert v6["finished_units_short"] == 150 and sorted(v6["short_of"]) == sorted([vlv.id, brk.id])
        # no shortage: products listed, nothing lost
        none = CH.downstream(db, vlv.id, a.id, 0)
        assert none["finished_units_short"] == 0 and none["revenue_at_risk"] == 0 and len(none["products"]) == 2


def test_unknown_build_rate_splits_evenly_and_says_so(analyst):
    _import(analyst, "products", "ENG-V6,V6 engine assembly,Northway Motors,PLT-A,,3200\n")
    vlv = _part(analyst, "VLV-400")
    d = analyst.get(f"/api/parts/{vlv['id']}?plant_id=1").json()["chain"]
    assert d["exposure"]["revenue_per_day_unknown"] is True
    from app import db as dbmod
    with dbmod.SessionLocal() as db:
        ds = CH.downstream(db, vlv["id"], 1, 100)
    assert all(p["share_pct"] == 50 for p in ds["products"])
    assert any("split evenly" in f for f in ds["flags"])


def test_part_without_bom_has_unknown_customer_impact(analyst):
    from app import db as dbmod
    with dbmod.SessionLocal() as db:
        ds = CH.downstream(db, _part(analyst, "GSK-100")["id"], 1, 0)
        assert ds["products"]
        ds = CH.downstream(db, _part(analyst, "SEN-300")["id"], 1, 50)  # SEN-300 is not built at PLT-A
    assert ds["products"] == [] and "customer impact unknown" in ds["flags"][0]


def test_bom_import_validation(analyst):
    content = analyst.get("/api/imports/templates/bom").text + \
        "ENG-V6,GSK-100,0\nNOPE,GSK-100,1\nENG-V6,CLP-600,2\n"
    p = analyst.post("/api/imports/bom/preview", json={"content": content}).json()
    rows = {r["line"]: r for r in p["rows"]}
    assert "qty_per: must be more than 0" in rows[2]["errors"]
    assert rows[3]["unresolved"] and rows[4]["action"] == "create"


# ------------------------------------------------------------------ customer impact in context

def test_part_detail_carries_exposure_tier2_and_downstream(analyst):
    gsk = _part(analyst, "GSK-100")
    ch = analyst.get(f"/api/parts/{gsk['id']}?plant_id=1").json()["chain"]
    assert ch["exposure"]["customers"] == ["Northway Motors"]
    assert ch["exposure"]["revenue_per_day"] == 160000 and ch["exposure"]["days_of_cover"] == 6.0
    assert {x["tier2_code"] for x in ch["tier2"]} == {"GULF-HOU"}
    # the current plan runs GSK-100 at PLT-A short mid-horizon and a late PO clears it by the end:
    # customers still miss builds, so impact uses the peak backlog (100 gaskets = 50 V6), not the ending one (0)
    detail = analyst.get(f"/api/parts/{gsk['id']}?plant_id=1").json()["projection"]
    assert detail["ending_backlog"] == 0 and detail["peak_backlog"] == 100
    assert ch["downstream"]["finished_units_short"] == 50


def test_incident_customer_impact(analyst):
    inc = analyst.post("/api/incidents", json={"site_id": 1, "title": "Fire at Monterrey",
                                               "start_date": TODAY.isoformat(),
                                               "expected_restart_date": "2026-12-20"}).json()
    ci = analyst.get(f"/api/incidents/{inc['id']}").json()["customer_impact"]
    parts = {p["part_number"]: p for p in ci["parts"]}
    assert parts["GSK-100"]["ending_backlog"] == 2200 and parts["BRK-200"]["ending_backlog"] == 480
    by = {p["code"]: p for p in ci["products"]}
    # V6: gaskets 2200 / 2 = 1100; brackets 480 x 62.5% / 0.5 = 600 -> the larger, 1100
    assert by["ENG-V6"]["finished_units_short"] == 1100
    assert by["PMP-20"]["finished_units_short"] == 600   # 480 x 37.5% / 0.3
    assert ci["revenue_at_risk"] == 1100 * 3200 + 600 * 450
    assert ci["customers"][0]["customer"] == "Northway Motors"


# ------------------------------------------------------------------ tier 2 and single points

def test_supplier_profile_lists_tier2(analyst):
    acme = next(s for s in analyst.get("/api/suppliers").json() if s["code"] == "ACME")
    t2 = analyst.get(f"/api/suppliers/{acme['id']}").json()["tier2"]
    assert {(x["tier2_code"], x["part_number"]) for x in t2} == {("GULF-HOU", "GSK-100"), ("AHMSA-MCV", "BRK-200")}


def test_single_points_find_the_hidden_shared_tier2(analyst):
    sp = analyst.get("/api/chain/single-points").json()
    rows = {(r["part_number"], r["plant_code"]): r for r in sp["items"]}
    gsk = rows[("GSK-100", "PLT-A")]
    assert gsk["approved_sources"] == 2 and gsk["suppliers"] == 2
    assert [f["key"] for f in gsk["flags"]] == ["shared_tier2"] and gsk["shared_tier2"] == ["GULF-HOU"]
    assert gsk["severity"] == "high" and "Gulf Elastomers" in gsk["flags"][0]["detail"]
    sen = rows[("SEN-300", "PLT-B")]
    assert {f["key"] for f in sen["flags"]} == {"single_source", "shared_tier2"}
    assert "backup still in qualification" in sen["flags"][1]["detail"]
    vlv = rows[("VLV-400", "PLT-A")]
    assert [f["key"] for f in vlv["flags"]] == ["single_country"] and vlv["severity"] == "medium"
    assert sp["items"][0]["severity"] == "high"                          # worst first
    assert sp["counts"]["shared_tier2"] == 3 and sp["at_risk"] == 6


def test_new_tier2_source_removes_the_shared_flag(analyst):
    _import(analyst, "tier2", "NORTH-AKR,RUB-OH,Buckeye Rubber,Elastomer compound,GSK-100,Akron,US,41.08,-81.52,50,yes\n")
    rows = {(r["part_number"], r["plant_code"]): r for r in analyst.get("/api/chain/single-points").json()["items"]}
    # North still buys half from Gulf, but no longer only from Gulf; the intersection is still Gulf
    assert rows[("GSK-100", "PLT-A")]["shared_tier2"] == ["GULF-HOU"]
    # the flag is about dependency, not exclusivity: drop North's Gulf link and it clears
    from app import db as dbmod
    from app.models import Tier2Link, SupplierSite
    from sqlalchemy import select
    with dbmod.SessionLocal() as db:
        site = db.scalars(select(SupplierSite).where(SupplierSite.code == "NORTH-AKR")).one()
        db.delete(db.scalars(select(Tier2Link).where(Tier2Link.site_id == site.id,
                                                     Tier2Link.tier2_code == "GULF-HOU")).one())
        db.commit()
    rows = {(r["part_number"], r["plant_code"]): r for r in analyst.get("/api/chain/single-points").json()["items"]}
    assert rows[("GSK-100", "PLT-A")]["flags"] == []


def test_tier2_import_validation(analyst):
    content = analyst.get("/api/imports/templates/tier2").text + \
        "ACME-MTY,X1,X One,Resin,,Town,US,95,10,,\nACME-MTY,X2,X Two,Resin,,Town,US,30,,,\n" \
        "ACME-MTY,X3,X Three,Resin,,Town,US,30,10,150,\n"
    rows = {r["line"]: r for r in analyst.post("/api/imports/tier2/preview", json={"content": content}).json()["rows"]}
    assert any("outside -90..90" in e for e in rows[2]["errors"])
    assert any("both coordinates" in e for e in rows[3]["errors"])
    assert any("share_pct" in e for e in rows[4]["errors"])


# ------------------------------------------------------------------ map and region events

def test_map_has_every_node_located(analyst):
    m = analyst.get("/api/chain/map").json()
    assert len(m["plants"]) == 2 and len(m["sites"]) == 9 and m["missing_location"] == []
    gulf = next(t for t in m["tier2"] if t["code"] == "GULF-HOU")
    assert gulf["feeds"] == ["ACME-MTY", "FLEX-ELP", "NORTH-AKR", "SEAL-QRO"]
    assert {(l["site_id"], l["plant_id"]) for l in m["lanes"]}  # supply lanes site -> plant


def test_map_marks_sites_with_open_incidents(analyst):
    analyst.post("/api/incidents", json={"site_id": 1, "title": "Flood", "start_date": TODAY.isoformat()})
    m = analyst.get("/api/chain/map").json()
    assert [s["code"] for s in m["sites"] if s["incident"]] == ["ACME-MTY"]


def test_region_event_at_a_tier2_company(viewer):
    """A hurricane over Houston: no tier-1 site is there, but every gasket source mixes its rubber there."""
    r = viewer.post("/api/chain/region-impact", json={"lat": 29.76, "lon": -95.37, "radius_km": 150,
                                                      "outage_days": 14})
    assert r.status_code == 200  # what-if only, viewers may run it
    r = r.json()
    assert r["sites"] == [] and [t["code"] for t in r["tier2"]] == ["GULF-HOU"]
    assert r["indirect_sites"] == ["ACME-MTY", "FLEX-ELP", "NORTH-AKR", "SEAL-QRO"]
    aff = {(a["part_number"], a["plant_code"]): a for a in r["affected"]}
    gsk = aff[("GSK-100", "PLT-A")]
    assert not gsk["covered"] and gsk["days_of_cover"] == 6.0 and gsk["gap_days"] == 8.0
    assert gsk["part_units_short"] == 800 and "Gulf Elastomers" in gsk["hit_sources"][0]["why"]
    assert ("BRK-200", "PLT-A") not in aff  # brackets don't use Gulf rubber
    v6 = next(p for p in r["impact"]["products"] if p["code"] == "ENG-V6")
    assert v6["finished_units_short"] == 400                       # 800 gaskets / 2


def test_region_event_with_a_covering_source_outside(analyst):
    """Nashville only: PV-NSH is down but FLOW-IND (approved, Indianapolis) still ships VLV-400."""
    r = analyst.post("/api/chain/region-impact", json={"lat": 36.16, "lon": -86.78, "radius_km": 50}).json()
    assert [s["code"] for s in r["sites"]] == ["PV-NSH"]
    vlv = r["affected"][0]
    assert vlv["covered"] and vlv["covered_by"] == ["FLOW-IND"] and vlv["part_units_short"] == 0
    assert r["impact"]["finished_units_short"] == 0


def test_region_event_over_an_own_plant(analyst):
    r = analyst.post("/api/chain/region-impact", json={"lat": 31.7, "lon": -106.45, "radius_km": 40,
                                                       "outage_days": 5}).json()
    assert [p["code"] for p in r["plants"]] == ["PLT-B"] and [s["code"] for s in r["sites"]] == ["FLEX-ELP"]
    by = {p["code"]: p for p in r["impact"]["products"]}
    assert by["ENG-I4"]["finished_units_short"] == 150 and by["CLR-KIT"]["finished_units_short"] == 100  # 5 days


@pytest.mark.parametrize("body", [{"lat": 91, "lon": 0}, {"lat": 0, "lon": 200}, {"lat": 0, "lon": 0, "radius_km": 5},
                                  {"lat": 0, "lon": 0, "outage_days": 0}])
def test_region_event_input_checked(analyst, body):
    assert analyst.post("/api/chain/region-impact", json=body).status_code == 422


def test_coordinates_survive_a_reimport_without_them(analyst):
    _import(analyst, "sites", "ACME-MTY,ACME,Acme Monterrey Plant 2,Monterrey,MX,,\n")
    site = next(s for s in analyst.get("/api/chain/map").json()["sites"] if s["code"] == "ACME-MTY")
    assert site["lat"] == 25.6866
