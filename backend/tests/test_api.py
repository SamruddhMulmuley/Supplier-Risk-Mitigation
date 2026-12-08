"""End-to-end through the API on seeded data (today pinned to Sat 2026-12-05)."""
from datetime import date, timedelta

from conftest import TODAY


def ids(c):
    m = c.get("/api/meta").json()
    return ({p["code"]: p["id"] for p in m["plants"]}, {s["code"]: s["id"] for s in m["sites"]},
            {p["part_number"]: p["id"] for p in m["parts"]})


def gasket_outage(analyst, **scenario):
    plants, sites, parts = ids(analyst)
    inc = analyst.post("/api/incidents", json={
        "site_id": sites["ACME-MTY"], "title": "Fire at Acme Monterrey press line", "start_date": TODAY.isoformat(),
        "expected_restart_date": (TODAY + timedelta(days=10)).isoformat(), "restart_to_ship_days": 2,
        "notes": "Supplier call 07:30; press line 3 down"}).json()
    body = {"part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], "horizon_days": 12, **scenario}
    r = analyst.post(f"/api/incidents/{inc['id']}/scenarios", json=body)
    assert r.status_code == 200, r.text
    return inc, r.json(), (plants, sites, parts)


def test_outage_workflow_reproduces_gasket_examples(analyst):
    plants, sites, parts = ids(analyst)
    src = [s for s in analyst.get("/api/sources").json()
           if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]
    inc, sc, _ = gasket_outage(analyst, alternate_source_id=src["id"])
    res = sc["results"]
    # Example 1
    assert res["outage"]["first_shortage_day"] == 7
    assert res["outage"]["ending_backlog"] == 600
    assert res["outage"]["total_receipts"] == 0
    # normal supply has no shortage over the same horizon
    assert res["normal"]["first_shortage_date"] is None
    # quarantined 150 excluded: opening usable is 600, not 750
    assert sc["inputs"]["opening_usable"] == 600 and sc["inputs"]["quarantined"] == 150
    # BOX line converted once to EA (8 BOX = 400 EA) and counted once
    refs = {r["ref"]: r["qty"] for r in sc["inputs"]["receipts"]}
    assert refs["PO-4500/2"] == 400
    # Example 2: default request = outage backlog 600, capacity pool leaves 300 after PLT-B's 200
    alt = res["alternate"]
    assert alt["requested_qty"] == 600
    assert alt["capacity_available"] == 300
    assert alt["usable_qty"] == 300
    assert alt["arrival_day"] == 7
    assert alt["first_shortage_day"] == 10
    assert alt["remaining_shortage"] == 300
    assert alt["incremental_cost_before_freight"] == 360.0
    assert alt["freight_cost"] == 180.0
    # impact: affected parts/plants/POs; unrelated plant unaffected
    detail = analyst.get(f"/api/incidents/{inc['id']}").json()
    impact = detail["impact"]
    assert impact["plants"] == ["PLT-A"]
    assert set(impact["parts"]) == {"GSK-100", "BRK-200"}
    brk = [a for a in impact["affected"] if a["part_number"] == "BRK-200"][0]
    assert brk["single_sourced"] is True
    # reproducible
    rep = analyst.post(f"/api/scenarios/{sc['id']}/reproduce").json()
    assert rep["identical"] is True


def test_unrelated_plant_unaffected_by_outage(analyst):
    inc, sc, (plants, sites, parts) = gasket_outage(analyst)
    r = analyst.post(f"/api/incidents/{inc['id']}/scenarios",
                     json={"part_id": parts["GSK-100"], "plant_id": plants["PLT-B"], "horizon_days": 12}).json()
    assert r["results"]["outage"] == {**r["results"]["normal"], "label": "Outage",
                                      "assumptions": r["results"]["outage"]["assumptions"]}
    assert r["results"]["blocked_receipts"] == []


def test_in_transit_restore_requires_reason_and_counts_once(analyst):
    inc, sc, (plants, sites, parts) = gasket_outage(analyst)
    bad = analyst.post(f"/api/incidents/{inc['id']}/scenarios", json={
        "part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], "horizon_days": 12,
        "restored_receipts": [{"ref": "PO-4488/1", "reason": ""}]})
    assert bad.status_code == 422
    ok = analyst.post(f"/api/incidents/{inc['id']}/scenarios", json={
        "part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], "horizon_days": 12,
        "restored_receipts": [{"ref": "PO-4488/1", "reason": "Truck crossed border before the fire (BOL 99812)"},
                              {"ref": "PO-4500/1", "reason": "not in transit"}]}).json()
    out = ok["results"]["outage"]
    assert out["total_receipts"] == 200  # only the in-transit line, counted once
    assert out["ending_backlog"] == 400
    assert any(b["ref"] == "PO-4500/1" and "not in transit" in b["reason"] for b in ok["results"]["blocked_receipts"])


def test_example3_backup_readiness_seeded_valve(analyst):
    plants, sites, parts = ids(analyst)
    r = analyst.get("/api/backup-readiness", params={"part_id": parts["VLV-400"], "plant_id": plants["PLT-A"]}).json()
    b = r["backups"][0]
    assert b["site_code"] == "FLOW-IND"
    assert b["first_uncovered_day"] == 7
    assert b["earliest_backup_usable_day"] == 14
    assert b["uncovered_days"] == 7
    st = {i["key"]: i["status"] for i in b["inputs"]}
    assert st["activation_days"] == "verified" and st["production_days"] == "assumed"


def test_backup_with_unknown_lead_time_reports_unknown_not_day_one(analyst):
    plants, sites, parts = ids(analyst)
    r = analyst.get("/api/backup-readiness", params={"part_id": parts["SEN-300"], "plant_id": plants["PLT-B"]}).json()
    b = r["backups"][0]
    assert b["status"] == "unknown" and b["earliest_backup_usable_day"] is None and b["uncovered_days"] is None
    assert b["what_would_close_gap"][0].startswith("Backup approval status") or "missing lead-time" in " ".join(b["what_would_close_gap"])


def test_example4_po_pushout_exception(analyst):
    ex = analyst.get("/api/exceptions").json()["exceptions"]
    e = [x for x in ex if x["type"] == "po_pushed_out"][0]
    monday = date(2026, 12, 7)
    assert e["part_number"] == "HSE-500" and e["plant_code"] == "PLT-B"
    assert e["previous_commit_date"] == monday.isoformat()
    assert e["revised_commit_date"] == (monday + timedelta(days=4)).isoformat()  # Friday
    assert date.fromisoformat(e["shortage_date_now"]).weekday() == 2  # Wednesday
    assert e["shortage_date_now"] == "2026-12-09"
    assert e["moves_shortage"] is True
    assert e["owner"] == "raj.planner"
    assert e["record"]["entity"] == "po_line"


def test_exceptions_cover_types_and_sorted(analyst):
    data = analyst.get("/api/exceptions?status=all").json()
    types = {e["type"] for e in data["exceptions"]}
    for t in ("projected_shortage", "po_pushed_out", "po_late", "po_unconfirmed", "demand_increase",
              "inventory_stale", "sourcing_missing", "sourcing_incomplete", "backup_gap", "qualification_expiring"):
        assert t in types, t
    keys = [e["key_date"] for e in data["exceptions"] if e["status"] in ("open", "acknowledged")]
    assert keys == sorted(keys)
    assert all(e["owner"] and e["record"]["link"] for e in data["exceptions"])
    assert data["freshness"]["po_lines"] is not None


def test_demand_change_detection_only_flags_real_changes(analyst):
    ex = analyst.get("/api/exceptions?status=all").json()["exceptions"]
    dem = [e for e in ex if e["type"] in ("demand_increase", "demand_pull_in")]
    assert [(e["part_number"], e["plant_code"]) for e in dem] == [("GSK-100", "PLT-B")]
    e = dem[0]
    assert e["impact_units"] == 300 and e["moves_shortage"] is True
    assert e["shortage_date_before"] == "2026-12-28" and e["shortage_date_now"] == "2026-12-13"
    noisy = [e for e in ex if e["type"] == "sourcing_incomplete"]
    assert [(e["part_number"], e["title"].split()[1]) for e in noisy] == [("SEN-300", "OMNI-SJC")]


def test_reimport_creates_no_duplicates(analyst):
    content = analyst.get("/api/imports/templates/po_lines").text + \
        "PO-9001,1,GSK-100,PLT-A,ACME-MTY,100,EA,,2026-12-20,,yes,no,open,ana.buyer\n"
    for expected in ("create", "unchanged"):
        p = analyst.post("/api/imports/po_lines/preview", json={"filename": "x.csv", "content": content}).json()
        assert p["counts"] == {expected: 1}
        analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    pos = analyst.get(f"/api/parts/{ids(analyst)[2]['GSK-100']}", params={"plant_id": ids(analyst)[0]["PLT-A"]}).json()
    assert sum(1 for x in pos["po_lines"] if x["ref"] == "PO-9001/1") == 1
    # revised commit keeps original and previous dates
    p = analyst.post("/api/imports/po_lines/preview", json={"filename": "x.csv", "content": content.replace("2026-12-20", "2026-12-24")}).json()
    assert p["counts"] == {"update": 1}
    analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    line = [x for x in analyst.get(f"/api/parts/{ids(analyst)[2]['GSK-100']}", params={"plant_id": ids(analyst)[0]["PLT-A"]}).json()["po_lines"] if x["ref"] == "PO-9001/1"][0]
    assert line["original_commit_date"] == "2026-12-20" and line["previous_commit_date"] == "2026-12-20"
    assert line["commit_date"] == "2026-12-24" and len(line["history"]) == 2


def test_import_preview_row_errors_and_unresolved(analyst):
    content = ("part_number,plant_code,as_of,usable_qty,quarantined_qty\n"
               "GSK-100,PLT-A,2026-12-05,600,150\n"
               "NOPE-1,PLT-A,2026-12-05,10,0\n"
               "GSK-100,PLT-A,not-a-date,10,0\n"
               "GSK-100,PLT-B,2026-12-05,,0\n")
    p = analyst.post("/api/imports/inventory/preview", json={"content": content}).json()
    rows = p["rows"]
    assert rows[0]["action"] == "unchanged"
    assert rows[1]["action"] == "error" and "does not match any part" in rows[1]["unresolved"][0]
    assert "cannot read" in rows[2]["errors"][0]
    assert rows[3]["errors"] == ["usable_qty: required"]  # blank is unknown, never zero
    res = analyst.post(f"/api/imports/batches/{p['batch_id']}/commit").json()
    assert res["applied"]["error"] == 3
    again = analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert again.status_code == 409


def test_missing_inventory_is_unknown_not_zero(analyst):
    plants, sites, parts = ids(analyst)
    r = analyst.get(f"/api/parts/{parts['CLP-600']}", params={"plant_id": plants["PLT-B"]}).json()
    assert r["inventory"] is None
    assert r["confidence"]["level"] == "low"
    assert any(f["name"] == "Usable stock" and f["status"] == "unknown" for f in r["input_flags"])


def test_permissions_enforced_at_api(analyst, approver, viewer, client):
    plants, sites, parts = ids(analyst)
    assert client.get("/api/exceptions").status_code == 401
    assert viewer.post("/api/incidents", json={"site_id": sites["ACME-MTY"], "title": "x" * 5,
                                               "start_date": TODAY.isoformat()}).status_code == 403
    src = [s for s in analyst.get("/api/sources").json()
           if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]
    inc, sc, _ = gasket_outage(analyst, alternate_source_id=src["id"])
    d = analyst.post("/api/decisions", json={
        "incident_id": inc["id"], "scenario_id": sc["id"], "part_id": parts["GSK-100"], "plant_id": plants["PLT-A"],
        "option": "alternate_source", "rationale": "Northline 300 units day 7 cuts backlog in half",
        "owner": "ana.buyer", "due_date": (TODAY + timedelta(days=2)).isoformat()}).json()
    assert d["allocated_qty"] == 300 and d["estimated_cost"] == 540.0
    assert analyst.post(f"/api/decisions/{d['id']}/approve", json={}).status_code == 403
    assert approver.post(f"/api/decisions/{d['id']}/approve", json={}).json()["status"] == "approved"
    assert analyst.post(f"/api/decisions/{d['id']}/complete", json={"note": ""}).status_code == 422
    assert analyst.post(f"/api/decisions/{d['id']}/complete", json={"note": "PO-N100 placed"}).json()["status"] == "completed"
    assert analyst.post(f"/api/decisions/{d['id']}/verify", json={"note": "seen"}).status_code == 403
    v = approver.post(f"/api/decisions/{d['id']}/verify", json={"note": "Receipt RC-1 inspected OK"}).json()
    assert v["status"] == "verified" and v["verified_by"] == "pat.approver"
    # supplier status decisions need approver
    sup = analyst.get("/api/suppliers").json()[0]
    body = {"decision": "hold", "effective_from": TODAY.isoformat(), "rationale": "Fire at main site"}
    assert analyst.post(f"/api/suppliers/{sup['id']}/status-decisions", json=body).status_code == 403
    assert approver.post(f"/api/suppliers/{sup['id']}/status-decisions", json=body).status_code == 200
    log = approver.get("/api/audit?limit=200").json()["items"]
    actions = {(a["entity"], a["action"]) for a in log}
    for k in [("incident", "create"), ("scenario", "run"), ("decision", "propose"), ("decision", "approve"),
              ("decision", "complete"), ("decision", "verify_closure"), ("supplier_status", "status_decision")]:
        assert k in actions, k


def test_shared_capacity_pool_allocated_once(analyst, approver):
    plants, sites, parts = ids(analyst)
    src = [s for s in analyst.get("/api/sources").json()
           if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]
    inc, sc, _ = gasket_outage(analyst, alternate_source_id=src["id"])
    common = {"incident_id": inc["id"], "scenario_id": sc["id"], "part_id": parts["GSK-100"],
              "plant_id": plants["PLT-A"], "option": "alternate_source", "rationale": "take pool capacity",
              "owner": "ana.buyer", "due_date": TODAY.isoformat()}
    d1 = analyst.post("/api/decisions", json=common).json()
    d2 = analyst.post("/api/decisions", json={**common, "allocated_qty": 100}).json()
    assert approver.post(f"/api/decisions/{d1['id']}/approve", json={}).status_code == 200
    # 500 pool - 200 (PLT-B) - 300 (d1) = 0 left
    r = approver.post(f"/api/decisions/{d2['id']}/approve", json={})
    assert r.status_code == 409 and "capacity pool" in r.json()["detail"]


def test_supplier_metrics_definitions_and_denominators(analyst):
    sup = [s for s in analyst.get("/api/suppliers").json() if s["code"] == "ACME"][0]
    prof = analyst.get(f"/api/suppliers/{sup['id']}").json()
    m = prof["metrics"]["current"]
    assert m["otd_denominator"] > 0 and 0 <= m["otd_pct"] <= 100
    assert m["inspected_units"] > 0 and m["dpm"] is not None
    assert "ORIGINAL supplier commitment" in prof["metrics"]["definitions"]["otd"]
    assert len(prof["metrics"]["trend"]) == 6


def test_preview_saves_nothing_and_matches_run(analyst, viewer):
    plants, sites, parts = ids(analyst)
    src = [s for s in analyst.get("/api/sources").json()
           if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]
    inc, sc, _ = gasket_outage(analyst, alternate_source_id=src["id"])
    body = {"part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], "horizon_days": 12,
            "alternate_source_id": src["id"], "restored_receipts": [{"ref": "PO-4488/1", "reason": ""}]}
    p = viewer.post(f"/api/incidents/{inc['id']}/scenarios/preview", json=body)
    assert p.status_code == 200 and p.json()["id"] is None
    assert p.json()["results"] == sc["results"]  # blank-reason restore ignored in preview
    assert len(analyst.get(f"/api/incidents/{inc['id']}").json()["scenarios"]) == 1


def test_summary_counts_for_roles(analyst, approver):
    a = analyst.get("/api/summary").json()
    assert a["counts"]["mine"] == len(a["my_exceptions"]) or a["counts"]["mine"] > 8
    assert all(e["owner"] == "ana.buyer" for e in a["my_exceptions"])
    assert approver.get("/api/summary").json()["counts"]["decisions_awaiting_me"] == 0
