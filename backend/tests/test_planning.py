"""Batch 3: partial / multi-site outages, held lots, combined responses, MOQ and order
multiples, supplier calendars and the cost of being short."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app import engine as E
from app import db as dbmod
from app.models import Scenario
from conftest import TODAY


def ids(c):
    m = c.get("/api/meta").json()
    return ({p["code"]: p["id"] for p in m["plants"]}, {s["code"]: s["id"] for s in m["sites"]},
            {p["part_number"]: p["id"] for p in m["parts"]})


def incident(c, site="ACME-MTY", **kw):
    _, sites, _ = ids(c)
    body = {"site_id": sites[site], "title": "Press line fire", "start_date": TODAY.isoformat(),
            "expected_restart_date": (TODAY + timedelta(days=10)).isoformat(), "restart_to_ship_days": 2, **kw}
    r = c.post("/api/incidents", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def scenario(c, inc, part="GSK-100", plant="PLT-A", save=False, **kw):
    plants, _, parts = ids(c)
    body = {"part_id": parts[part], "plant_id": plants[plant], "horizon_days": 12, **kw}
    url = f"/api/incidents/{inc['id']}/scenarios" + ("" if save else "/preview")
    r = c.post(url, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def gasket_alt(c):
    return [s for s in c.get("/api/sources").json()
            if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]


def lot_id(c, part="GSK-100", plant="PLT-A"):
    plants, _, parts = ids(c)
    return c.get(f"/api/parts/{parts[part]}", params={"plant_id": plants[plant]}).json()["lots"][0]["id"]


# ------------------------------------------------------------------ engine units

def test_order_quantity_and_moq_sizing():
    assert E.order_quantity(120, 250, 50) == (250.0, ["raised to minimum order 250"])
    q, notes = E.order_quantity(310, 250, 50)
    assert q == 350 and "multiple of 50" in notes[0]
    assert E.order_quantity(0, 250, 50) == (0.0, [])
    base = dict(source_id=1, site_id=1, arrival_date=TODAY, approved_for_plant=True, revision_ok=True,
                premium_per_unit=2.0, min_order_qty=250, order_multiple=50)
    r = E.size_alternate(E.AlternateOffer(requested_qty=310, capacity_available=1000, **base))
    assert r.usable_qty == r.ordered_qty == 350 and r.excess_over_request == 40
    r = E.size_alternate(E.AlternateOffer(requested_qty=310, capacity_available=330, **base))
    assert r.usable_qty == 300  # capacity floored to the order multiple
    r = E.size_alternate(E.AlternateOffer(requested_qty=310, capacity_available=200, **base))
    assert r.usable_qty == 0  # capacity cannot meet the minimum order


def test_working_days_skip_closures():
    c = [E.Closure(date(2026, 12, 24), date(2027, 1, 1), "Year-end shutdown")]
    assert E.add_working_days(date(2026, 12, 10), 5, c) == (date(2026, 12, 15), [])
    d, hit = E.add_working_days(date(2026, 12, 20), 6, c)
    assert d == date(2027, 1, 4) and hit == ["Year-end shutdown"]  # 4 days before, 9 closed, 2 after
    d, hit = E.add_working_days(date(2026, 12, 26), 0, c)  # cannot ship on a closed day
    assert d == date(2027, 1, 2)


# ------------------------------------------------------------------ outages

def test_partial_outage_keeps_share_of_receipts(analyst):
    inc = incident(analyst, capacity_pct=50)
    assert inc["capacity_pct"] == 50
    res = scenario(analyst, inc)["results"]
    blocked = {b["ref"]: b for b in res["blocked_receipts"]}
    assert blocked["PO-4500/1"]["qty"] == 200 and "50%" in blocked["PO-4500/1"]["reason"]
    assert res["outage"]["ending_backlog"] == 100  # vs 600 fully down
    full = scenario(analyst, incident(analyst))["results"]
    assert full["outage"]["ending_backlog"] == 600


def test_multi_site_incident(analyst):
    plants, sites, parts = ids(analyst)
    bad = analyst.post("/api/incidents", json={
        "site_id": sites["ACME-MTY"], "title": "Hurricane", "start_date": TODAY.isoformat(),
        "extra_sites": [{"site_id": sites["ACME-MTY"]}]})
    assert bad.status_code == 422  # a site cannot be listed twice
    inc = incident(analyst, title="Regional power cut", extra_sites=[
        {"site_id": sites["NORTH-AKR"], "expected_restart_date": (TODAY + timedelta(days=6)).isoformat(),
         "capacity_pct": 25}])
    assert [s["site_code"] for s in inc["sites"]] == ["ACME-MTY", "NORTH-AKR"]
    impact = analyst.get(f"/api/incidents/{inc['id']}").json()["impact"]
    assert set(impact["plants"]) == {"PLT-A", "PLT-B"}
    gsk_a = [a for a in impact["affected"] if a["part_number"] == "GSK-100" and a["plant_code"] == "PLT-A"]
    assert len(gsk_a) == 1 and set(gsk_a[0]["hit_sites"]) == {"ACME-MTY", "NORTH-AKR"}
    assert gsk_a[0]["held_qty"] == 150
    res = scenario(analyst, inc)["results"]
    assert {o["site_code"] for o in res["outages"]} == {"ACME-MTY", "NORTH-AKR"}
    # PATCH replaces the extra sites and is audited
    r = analyst.patch(f"/api/incidents/{inc['id']}", json={"extra_sites": []})
    assert r.status_code == 200 and len(r.json()["sites"]) == 1


# ------------------------------------------------------------------ responses

def test_combined_plan_and_costs(analyst):
    plants, _, _ = ids(analyst)
    inc = incident(analyst)
    res = scenario(analyst, inc, alternate_source_id=gasket_alt(analyst)["id"], responses=[
        {"type": "transfer", "from_plant_id": plants["PLT-B"], "qty": 200, "transfer_days": 2, "freight_cost": 150},
        {"type": "lot_release", "lot_id": lot_id(analyst)}])["results"]
    by = {r["key"]: r for r in res["responses"]}
    assert by["r0"]["label"] == "NORTH-AKR" and by["r0"]["ending_backlog"] == 300  # acceptance example 2 unchanged
    assert res["alternate"]["incremental_cost_before_freight"] == 360.0
    assert by["r1"]["usable_qty"] == 200 and by["r1"]["ending_backlog"] == 400
    assert by["r2"]["usable_qty"] == 150 and by["r2"]["arrival_date"] == (TODAY + timedelta(days=4)).isoformat()
    plan = res["plan"]
    assert plan["ending_backlog"] == 0 and plan["response_cost"] == 540 + 150
    costs = res["costs"]
    assert costs["rate_per_unit_day"] == 12 and costs["rate_status"] == "confirmed"
    rows = {o["key"]: o for o in costs["options"]}
    assert rows["outage"]["shortage_cost"] == rows["outage"]["backlog_unit_days"] * 12
    assert rows["outage"]["label"] == "Do nothing (outage)" and rows["r0"]["label"] == "Outage + NORTH-AKR"
    assert costs["best"] == "plan"


def test_unknown_shortage_cost_is_not_zero(analyst):
    inc = incident(analyst, site="SEAL-QRO")
    plants, _, parts = ids(analyst)
    analyst.patch(f"/api/parts/{parts['GSK-100']}", json={"shortage_cost_per_unit_day": None})
    res = scenario(analyst, inc, plant="PLT-B", horizon_days=20)["results"]
    assert res["outage"]["shortage_cost"] is None and res["outage"]["total_cost"] is None
    assert res["costs"]["rate_status"] == "unknown"
    # a planner-entered rate is used and marked assumed
    res = scenario(analyst, inc, plant="PLT-B", horizon_days=20, shortage_cost_per_unit_day=5)["results"]
    assert res["costs"]["rate_status"] == "assumed"
    assert res["outage"]["shortage_cost"] == res["outage"]["backlog_unit_days"] * 5


def test_transfer_is_capped_by_donor_stock_and_warns(analyst):
    plants, _, _ = ids(analyst)
    res = scenario(analyst, incident(analyst), responses=[
        {"type": "transfer", "from_plant_id": plants["PLT-B"], "qty": 5000}])["results"]
    t = res["responses"][0]
    assert t["usable_qty"] == 800 and "only 800 usable" in t["limited_by"][0]
    assert t["donor_first_shortage_after"] is not None and t["flags"]
    r = analyst.post(f"/api/incidents/{incident(analyst)['id']}/scenarios/preview", json={
        "part_id": ids(analyst)[2]["GSK-100"], "plant_id": plants["PLT-A"],
        "responses": [{"type": "transfer", "from_plant_id": plants["PLT-A"], "qty": 10}]})
    assert r.status_code == 422  # cannot transfer from yourself


def test_expedite_rules(analyst):
    plants, _, parts = ids(analyst)
    lines = analyst.get(f"/api/parts/{parts['VLV-400']}", params={"plant_id": plants["PLT-A"]}).json()["po_lines"]
    late = [x for x in lines if x["commit_date"] == (TODAY + timedelta(days=12)).isoformat()][0]
    # valve primary PV-NSH is fine; the outage is elsewhere, so the PO can be pulled in
    inc = incident(analyst, site="FLOW-IND")
    res = scenario(analyst, inc, part="VLV-400", horizon_days=20, responses=[
        {"type": "expedite", "po_line_id": late["id"], "new_dock_date": (TODAY + timedelta(days=6)).isoformat(),
         "cost": 900}])["results"]
    e = res["responses"][0]
    assert "error" not in e and e["usable_qty"] == 700 and e["cost_total"] == 900
    assert e["ending_backlog"] <= res["outage"]["ending_backlog"]
    # a PO from the site that is down cannot be expedited
    gsk = analyst.get(f"/api/parts/{parts['GSK-100']}", params={"plant_id": plants["PLT-A"]}).json()["po_lines"]
    blocked = [x for x in gsk if x["commit_date"] == (TODAY + timedelta(days=3)).isoformat()][0]
    res = scenario(analyst, incident(analyst), responses=[
        {"type": "expedite", "po_line_id": blocked["id"], "new_dock_date": (TODAY + timedelta(days=1)).isoformat()}])["results"]
    assert "site that is down" in res["responses"][0]["error"]


def test_lot_release_needs_a_date(analyst):
    lot = lot_id(analyst, "SEN-300", "PLT-B")
    inc = incident(analyst, site="SENS-PEN")
    res = scenario(analyst, inc, part="SEN-300", plant="PLT-B", responses=[{"type": "lot_release", "lot_id": lot}])["results"]
    assert "no expected release date" in res["responses"][0]["error"]
    res = scenario(analyst, inc, part="SEN-300", plant="PLT-B", responses=[
        {"type": "lot_release", "lot_id": lot, "release_date": (TODAY + timedelta(days=2)).isoformat(),
         "reason": "8D closed early"}])["results"]
    assert res["responses"][0]["usable_qty"] == 40
    assert any(f["name"] == "Lot S-0442 release" and f["status"] == "assumed" and "8D closed early" in f["note"]
               for f in res["confidence"]["inputs"])


def test_moq_and_calendar_on_alternate(analyst):
    plants, _, parts = ids(analyst)
    flow = [s for s in analyst.get("/api/sources").json() if s["site_code"] == "FLOW-IND"][0]
    assert flow["min_order_qty"] == 250 and flow["order_multiple"] == 50
    assert flow["closures"] and flow["closures"][0]["reason"] == "Year-end shutdown"
    inc = incident(analyst, site="PV-NSH")
    now = scenario(analyst, inc, part="VLV-400", horizon_days=30,
                   responses=[{"type": "alternate", "source_id": flow["id"], "qty": 120}])["results"]["responses"][0]
    assert now["ordered_qty"] == 250 and now["excess"] == 130 and now["calendar_note"] == ""
    later_start = date(2026, 12, 18)
    later = scenario(analyst, inc, part="VLV-400", horizon_days=30, start_date=later_start.isoformat(),
                     responses=[{"type": "alternate", "source_id": flow["id"], "qty": 300}])["results"]["responses"][0]
    lead_no_closure = (date.fromisoformat(now["arrival_date"]) - TODAY).days
    assert (date.fromisoformat(later["arrival_date"]) - later_start).days > lead_no_closure
    assert "Year-end shutdown" in later["calendar_note"]


# ------------------------------------------------------------------ decisions, reproduce

def test_decision_per_response_and_plan_part(analyst):
    plants, _, parts = ids(analyst)
    inc = incident(analyst)
    sc = scenario(analyst, inc, save=True, alternate_source_id=gasket_alt(analyst)["id"], responses=[
        {"type": "lot_release", "lot_id": lot_id(analyst), "reason": "re-check booked"}])
    base = {"incident_id": inc["id"], "scenario_id": sc["id"], "part_id": parts["GSK-100"], "plant_id": plants["PLT-A"],
            "option": "other", "rationale": "Carry out the plan", "owner": "ana.buyer",
            "due_date": (TODAY + timedelta(days=3)).isoformat()}
    d = analyst.post("/api/decisions", json={**base, "response_key": "plan:1"}).json()
    assert d["option"] == "other" and d["allocated_qty"] == 150 and d["details"]["type"] == "lot_release"
    d = analyst.post("/api/decisions", json={**base, "response_key": "r0"}).json()
    assert d["option"] == "alternate_source" and d["site_code"] == "NORTH-AKR" and d["allocated_qty"] == 300
    assert d["capacity_pool_id"] is not None
    assert analyst.post("/api/decisions", json={**base, "response_key": "r9"}).status_code == 422
    # the legacy way (option=alternate_source, no key) still picks the first alternate
    d = analyst.post("/api/decisions", json={**base, "option": "alternate_source"}).json()
    assert d["details"]["response_key"] == "r0"


def test_legacy_scenario_still_reproduces(analyst):
    inc = incident(analyst)
    sc = scenario(analyst, inc, save=True, alternate_source_id=gasket_alt(analyst)["id"])
    with dbmod.SessionLocal() as db:
        s = db.get(Scenario, sc["id"])
        f = dict(s.frozen_inputs)
        out = {k: v for k, v in f.pop("outages")[0].items() if k != "capacity_pct"}
        alt = {k: v for k, v in f.pop("responses")[0].items() if k != "type"}
        f.pop("shortage_rate")
        s.frozen_inputs = {**f, "outage": out, "alternate": alt}
        from app import services as S
        s.results = S.compute_outage_scenario(s.frozen_inputs)
        db.commit()
    r = analyst.post(f"/api/scenarios/{sc['id']}/reproduce").json()
    assert r["identical"] and r["outage_backlog"] == 600 and r["alternate_backlog"] == 300


# ------------------------------------------------------------------ data in

def test_lots_and_closures_import(analyst):
    lots = analyst.get("/api/imports/templates/lots").text + \
        f"BRK-200,PLT-A,B-77,60,hold,Paint defect,{(TODAY + timedelta(days=2)).isoformat()},{TODAY.isoformat()}\n" + \
        f"BRK-200,PLT-A,B-78,-5,hold,,,{TODAY.isoformat()}\n"
    p = analyst.post("/api/imports/lots/preview", json={"filename": "lots.csv", "content": lots}).json()
    assert p["counts"]["error"] == 1
    closures = analyst.get("/api/imports/templates/site_closures").text + "ACME-SAL,2026-12-20,2026-12-10,bad\n"
    p = analyst.post("/api/imports/site_closures/preview", json={"filename": "c.csv", "content": closures}).json()
    assert p["counts"]["error"] == 1
    good = analyst.get("/api/imports/templates/site_closures").text + "ACME-SAL,2026-12-20,2026-12-22,Inventory count\n"
    p = analyst.post("/api/imports/site_closures/preview", json={"filename": "c.csv", "content": good}).json()
    assert analyst.post(f"/api/imports/batches/{p['batch_id']}/commit").status_code == 200
    src = [s for s in analyst.get("/api/sources").json() if s["site_code"] == "ACME-SAL"]
    assert all(any(c["reason"] == "Inventory count" for c in s["closures"]) for s in src)


def test_patch_part_shortage_cost(analyst, viewer):
    _, _, parts = ids(analyst)
    url = f"/api/parts/{parts['BRK-200']}"
    assert viewer.patch(url, json={"shortage_cost_per_unit_day": 9}).status_code == 403
    assert analyst.patch(url, json={"shortage_cost_per_unit_day": -1}).status_code == 422
    r = analyst.patch(url, json={"shortage_cost_per_unit_day": 9})
    assert r.status_code == 200 and r.json()["shortage_cost_per_unit_day"] == 9
    assert any(a["action"] == "update" and a["entity"] == "part" for a in analyst.get("/api/audit?limit=200").json()["items"])
