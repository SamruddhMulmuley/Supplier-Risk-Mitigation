"""Batch 7: lot containment and supplier corrective actions (8D)."""
from datetime import date, timedelta

import pytest
from conftest import TODAY, as_user

# In the seed (today 2026-12-05) PLT-A has 600 usable GSK-100. The latest receipts from ACME-MTY:
#   ACME-261202  2026-12-02  400   -> FIFO: all 400 on hand
#   ACME-261201  2026-12-01  500   -> 200 on hand, 300 used
#   ACME-261118  2026-11-18  400   -> all used
SCOPE = {"title": "Gasket leak at the sealing bead", "part_id": 1, "site_id": 1, "defect": "Leak test failures",
         "received_from": "2026-11-15", "received_to": "2026-12-05", "owner": "quinn.sqe"}


def _lots(c):
    return {x["lot_number"]: x for x in c["lots"]}


def _open(c, **kw):
    r = c.post("/api/containments", json={**SCOPE, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _opening(c, part_id=1, plant_id=1):
    p = c.get(f"/api/parts/{part_id}?plant_id={plant_id}").json()["projection"]
    return {"opening_usable": p["rows"][0]["opening"], "first_shortage_date": p["first_shortage_date"],
            "notes": p["assumptions"]}


# --------------------------------------------------------------------------- scope and where the lots are

def test_suspect_lots_on_hand_by_fifo_and_used(analyst):
    c = _open(analyst, hold=False)
    lots = _lots(c)
    assert set(lots) == {"ACME-261202", "ACME-261201", "ACME-261118"}
    assert (lots["ACME-261202"]["on_hand_qty"], lots["ACME-261202"]["consumed_qty"]) == (400, 0)
    assert (lots["ACME-261201"]["on_hand_qty"], lots["ACME-261201"]["consumed_qty"]) == (200, 300)
    assert (lots["ACME-261118"]["on_hand_qty"], lots["ACME-261118"]["state"]) == (0, "consumed")
    assert all(x["on_hand_basis"] == "estimate" for x in c["lots"])
    t = c["totals"]
    assert (t["on_hand"], t["consumed"], t["to_hold"], t["estimated"]) == (600, 700, 2, True)
    assert c["status"] == "open" and c["number"] == "CN-0001"


def test_explicit_lots_and_scope_checks(analyst, viewer):
    c = _open(analyst, received_from=None, received_to=None, lot_numbers=["ACME-261202"], hold=False)
    assert [x["lot_number"] for x in c["lots"]] == ["ACME-261202"]
    bad = [({"received_from": None, "received_to": None}, 422, "name the suspect lots"),
           ({"received_to": None}, 422, "both ends"),
           ({"received_from": "2026-12-05", "received_to": "2026-11-01"}, 422, "after"),
           ({"received_from": None, "received_to": None, "lot_numbers": ["NOPE-1"]}, 422, "NOPE-1"),
           ({"received_from": "2020-01-01", "received_to": "2020-01-31"}, 422, "matches"),
           ({"severity": "huge"}, 422, "severity"),
           ({"owner": "nobody"}, 400, "unknown user")]
    for kw, code, text in bad:
        r = analyst.post("/api/containments", json={**SCOPE, **kw})
        assert r.status_code == code and text in r.text, (kw, r.text)
    # a lot already in an open containment can't be contained twice
    r = analyst.post("/api/containments", json=SCOPE)
    assert r.status_code == 409 and "ACME-261202" in r.text and "CN-0001" in r.text
    assert viewer.post("/api/containments", json=SCOPE).status_code == 403


def test_a_lot_record_wins_over_the_estimate_and_is_not_held_twice(analyst):
    from test_chain import _import
    _import(analyst, "lots", "GSK-100,PLT-A,ACME-261201,150,hold,Customer complaint,,2026-12-05\n")
    c = _open(analyst)
    lot = _lots(c)["ACME-261201"]
    assert (lot["on_hand_qty"], lot["on_hand_basis"], lot["already_held"], lot["held_qty"]) == (150, "lot_record", True, 0)
    # the held lot is not in the 600 usable, so FIFO puts the other 200 usable in the older lot
    lots = _lots(c)
    assert (lots["ACME-261202"]["held_qty"], lots["ACME-261118"]["on_hand_qty"], lots["ACME-261118"]["held_qty"]) == (400, 200, 200)
    assert _opening(analyst)["opening_usable"] == 0
    analyst.post(f"/api/containments/{c['id']}/lots/{lot['id']}/disposition", json={"disposition": "scrap"})
    held = analyst.get("/api/parts/1?plant_id=1").json()["lots"]
    assert "ACME-261201" not in [x["lot_number"] for x in held]  # its quality-hold record is now scrapped


# --------------------------------------------------------------------------- what holding does

def test_impact_before_hold_and_hold_takes_stock_out_of_every_projection(analyst):
    before = _opening(analyst)
    assert before["opening_usable"] == 600
    c = _open(analyst, hold=False)
    imp = c["impact"][0]
    assert (imp["plant_code"], imp["pending_hold_qty"], imp["held_qty"]) == ("PLT-A", 600, 0)
    assert imp["first_shortage_without"] == "2026-12-21" and imp["first_shortage_with"] == TODAY.isoformat()
    assert (imp["peak_backlog_without"], imp["peak_backlog_with"], imp["extra_short"]) == (100, 700, 600)
    assert imp["downstream"]["customers"][0]["customer"] == "Northway Motors"
    assert imp["downstream"]["finished_units_short"] == 300  # 600 gaskets, 2 per V6
    assert _opening(analyst)["opening_usable"] == 600  # nothing held yet

    r = analyst.post(f"/api/containments/{c['id']}/hold").json()
    assert sorted(r["held_now"]) == ["ACME-261201", "ACME-261202"] and r["status"] == "contained"
    after = _opening(analyst)
    assert after["opening_usable"] == 0 and after["first_shortage_date"] == TODAY.isoformat()
    assert any("containment hold" in n and "CN-0001" in n for n in after["notes"])
    # the impact now compares against no hold, with nothing left to hold
    imp = r["impact"][0]
    assert (imp["held_qty"], imp["pending_hold_qty"], imp["extra_short"]) == (600, 0, 600)
    # days of cover and the exceptions queue see it too
    part = analyst.get("/api/parts/1?plant_id=1").json()
    assert part["chain"]["exposure"]["usable_qty"] == 0
    assert [x["number"] for x in part["containments"]] == ["CN-0001"]
    ex = [e for e in analyst.get("/api/exceptions?status=all").json()["exceptions"]
          if e["part_number"] == "GSK-100" and e["plant_code"] == "PLT-A" and e["type"] == "projected_shortage"]
    assert ex and ex[0]["key_date"] == TODAY.isoformat()
    # holding again changes nothing
    assert analyst.post(f"/api/containments/{c['id']}/hold").json()["held_now"] == []


def test_trace_of_suspect_parts_already_built(analyst):
    tr = _open(analyst, hold=False)["trace"]
    assert tr["consumed_qty"] == 700 and tr["built_from"] == "2026-11-18"
    assert tr["products"][0]["code"] == "ENG-V6" and tr["products"][0]["finished_units_short"] == 350
    assert tr["customers"][0]["customer"] == "Northway Motors"


# --------------------------------------------------------------------------- dispositions and closing

def test_dispositions_rules_and_stock(analyst, approver):
    c = _open(analyst)
    lots = _lots(c)
    url = lambda name: f"/api/containments/{c['id']}/lots/{lots[name]['id']}/disposition"  # noqa: E731
    assert analyst.post(url("ACME-261202"), json={"disposition": "sort", "good_qty": 300, "rejected_qty": 20}).status_code == 422
    assert analyst.post(url("ACME-261202"), json={"disposition": "burn"}).status_code == 422
    assert analyst.post(url("ACME-261118"), json={"disposition": "scrap"}).status_code == 422  # nothing on hand
    r = analyst.post(url("ACME-261202"), json={"disposition": "sort", "good_qty": 380, "rejected_qty": 20,
                                               "note": "100% leak test"})
    assert r.status_code == 200
    # 200 still held + 20 rejected today (today's snapshot predates the scrap); the 380 good are usable again
    assert _opening(analyst)["opening_usable"] == 380
    assert analyst.post(url("ACME-261202"), json={"disposition": "scrap"}).status_code == 409
    # using suspect stock as is is a deviation: approver only, with a reason
    assert analyst.post(url("ACME-261201"), json={"disposition": "use_as_is", "note": "customer accepts"}).status_code == 403
    assert approver.post(url("ACME-261201"), json={"disposition": "use_as_is", "note": "ok"}).status_code == 422
    r = approver.post(url("ACME-261201"), json={"disposition": "use_as_is",
                                                "note": "Northway deviation D-77 accepts this lot"}).json()
    assert _lots(r)["ACME-261201"]["good_qty"] == 200 and _opening(analyst)["opening_usable"] == 580
    # tomorrow's snapshot already reflects the scrap: only today's is reduced
    from app import services as S
    from app.db import SessionLocal
    with SessionLocal() as db:
        assert S.containment_held(db, 1, 1, TODAY)[0] == 20
        assert S.containment_held(db, 1, 1, TODAY + timedelta(days=1))[0] == 0


def test_close_needs_dispositions_and_a_customer_decision(analyst):
    c = _open(analyst)
    cid = c["id"]
    assert "disposition first" in analyst.post(f"/api/containments/{cid}/close",
                                               json={"note": "All resolved with supplier"}).text
    for x in c["lots"]:
        if x["on_hand_qty"]:
            analyst.post(f"/api/containments/{cid}/lots/{x['id']}/disposition", json={"disposition": "return"})
    r = analyst.post(f"/api/containments/{cid}/close", json={"note": "All resolved with supplier"})
    assert r.status_code == 422 and "700" in r.text and "customer_decision" in r.text
    assert analyst.post(f"/api/containments/{cid}/close", json={"note": "short", "customer_decision": "notified"}).status_code == 422
    r = analyst.post(f"/api/containments/{cid}/close", json={"note": "Returned to Acme; Northway informed",
                                                             "customer_decision": "notified"}).json()
    assert r["status"] == "closed" and r["customer_decision"] == "notified" and r["impact"] == []
    assert analyst.post(f"/api/containments/{cid}/hold").status_code == 409
    assert analyst.post(f"/api/containments/{cid}/close", json={"note": "Returned to Acme again"}).status_code == 409
    # returned material stays out of today's snapshot, and the lots are free for a new containment
    assert _opening(analyst)["opening_usable"] == 0
    assert analyst.post("/api/containments", json={**SCOPE, "hold": False}).status_code == 200
    audit = analyst.get("/api/audit?entity=containment").json()["items"]
    assert {"open", "hold", "disposition", "close"} <= {a["action"] for a in audit}


def test_containment_list_search_and_counts(analyst):
    _open(analyst, hold=False)
    _open(analyst, part_id=2, title="Bracket burrs", received_from="2026-11-25", received_to="2026-12-05", hold=False)
    page = analyst.get("/api/containments").json()
    assert page["total"] == 2 and page["counts"] == {"open": 2, "contained": 0, "closed": 0, "active": 2}
    assert [x["part_number"] for x in analyst.get("/api/containments?q=burrs").json()["items"]] == ["BRK-200"]
    assert analyst.get("/api/containments?q=ACME-261118").json()["total"] == 1  # matches a lot number
    assert analyst.get("/api/containments?status=closed").json()["total"] == 0
    prof = analyst.get("/api/suppliers/1").json()
    assert len(prof["containments"]) == 2


# --------------------------------------------------------------------------- corrective actions (8D)

def _actions(c, number):
    return [a for a in c.get("/api/actions?status=all&source=corrective_action&limit=200").json()["items"]
            if a["title"].startswith(number)]


def test_seeded_corrective_actions(analyst):
    page = analyst.get("/api/cars").json()
    assert [(x["number"], x["stage"], x["overdue"]) for x in page["items"]] == [
        ("SCAR-0001", "root_cause", True), ("SCAR-0002", "verification", False)]
    assert page["counts"]["overdue"] == 1 and page["counts"]["open"] == 2
    assert [x["number"] for x in analyst.get("/api/cars?status=overdue").json()["items"]] == ["SCAR-0001"]
    # each open stage is a supplier action for the owner
    a = _actions(analyst, "SCAR-0001")
    assert len(a) == 1 and a[0]["owner"] == "quinn.sqe" and a[0]["overdue"]
    # it closes itself when the stage moves on, so it can't be marked done by hand
    r = analyst.post(f"/api/actions/{a[0]['id']}/complete", json={"note": "chased"})
    assert r.status_code == 409 and "closes itself" in r.text
    # Acme's die fix has not halved the defect rate
    ev = analyst.get("/api/cars/2").json()["effectiveness"]
    assert ev["verdict"] == "not_effective" and ev["after"]["dpm"] < ev["before"]["dpm"]
    prof = analyst.get("/api/suppliers/1").json()
    assert [x["number"] for x in prof["corrective_actions"]] == ["SCAR-0002"]


def test_corrective_action_lifecycle(analyst, approver, viewer):
    new = {"site_id": 4, "part_id": 1, "title": "Gasket hardness out of spec", "problem": "Shore A 78, spec 70±5",
           "severity": "critical", "owner": "ana.buyer", "supplier_contact": "QA lead"}
    assert viewer.post("/api/cars", json=new).status_code == 403
    car = analyst.post("/api/cars", json=new).json()
    cid, num = car["id"], car["number"]
    assert car["stage"] == "containment" and car["stage_due"] == (TODAY + timedelta(days=1)).isoformat()  # critical
    assert [a["owner"] for a in _actions(analyst, num)] == ["ana.buyer"]
    url = f"/api/cars/{cid}/respond"
    assert analyst.post(url, json={"accept": True, "containment_response": "ok"}).status_code == 422
    assert analyst.post(url, json={"accept": False, "note": "no"}).status_code == 422
    r = analyst.post(url, json={"accept": False, "note": "Sorting plan does not cover stock in transit"}).json()
    assert r["rejections"] == 1 and r["stage"] == "containment"
    assert r["stage_due"] == (TODAY + timedelta(days=8)).isoformat()
    acts = _actions(analyst, num)
    assert len(acts) == 2 and sum(a["status"] == "open" for a in acts) == 1
    assert any("Response rejected" in a["close_note"] for a in acts)
    r = analyst.post(url, json={"accept": True, "containment_response": "Sort at site and in transit; 3 lots quarantined"}).json()
    assert r["stage"] == "root_cause" and r["stage_due"] == (TODAY + timedelta(days=14)).isoformat()
    assert analyst.post(url, json={"accept": True, "root_cause": "Cure oven at 160 C, not 180 C"}).status_code == 422
    r = analyst.post(url, json={"accept": True, "root_cause": "Cure oven setpoint drifted to 160 C",
                                "corrective_action": "Oven controller replaced; setpoint locked"}).json()
    assert r["stage"] == "implementation" and r["steps"][1]["state"] == "done"
    assert analyst.post(url, json={"accept": True}).status_code == 422
    assert analyst.post(url, json={"accept": True, "implemented_on": (TODAY + timedelta(days=1)).isoformat()}).status_code == 422
    r = analyst.post(url, json={"accept": True, "implemented_on": TODAY.isoformat(),
                                "preventive_action": "Daily oven profile check"}).json()
    assert r["stage"] == "verification" and r["stage_due"] == (TODAY + timedelta(days=60)).isoformat()
    assert r["effectiveness"]["verdict"] == "not_enough_data"
    assert analyst.post(url, json={"accept": True}).status_code == 409
    # not enough data: closing as effective anyway is an approver call with a reason
    vurl = f"/api/cars/{cid}/verify"
    assert analyst.post(vurl, json={"effective": True}).status_code == 403
    assert approver.post(vurl, json={"effective": True}).status_code == 422
    # not effective sends it back to root cause
    r = analyst.post(vurl, json={"effective": False, "note": "Hardness still high on the first lot"}).json()
    assert r["stage"] == "root_cause" and r["implemented_on"] is None and r["rejections"] == 2
    assert [e["kind"] for e in r["events"]] == ["issued", "rejected", "accepted", "accepted", "accepted", "reopened"]
    assert analyst.post(f"/api/cars/{cid}/cancel", json={"note": "Supplier disqualified"}).status_code == 403
    r = approver.post(f"/api/cars/{cid}/cancel", json={"note": "Supplier disqualified for this part"}).json()
    assert r["stage"] == "cancelled"
    assert all(a["status"] == "done" for a in _actions(analyst, num))
    audit = {a["action"] for a in analyst.get("/api/audit?entity=corrective_action").json()["items"]}
    assert {"issue", "reject", "accept", "reopen", "cancel"} <= audit


def test_effective_fix_closes_on_the_data(analyst):
    from test_chain import _import
    car = analyst.post("/api/cars", json={"site_id": 4, "part_id": 1, "title": "Bead flash", "owner": "quinn.sqe"}).json()
    url = f"/api/cars/{car['id']}/respond"
    analyst.post(url, json={"accept": True, "containment_response": "100% visual inspection at the supplier"})
    analyst.post(url, json={"accept": True, "root_cause": "Worn trim die on press 2",
                            "corrective_action": "Die replaced and added to PM plan"})
    analyst.post(url, json={"accept": True, "implemented_on": TODAY.isoformat()})
    rows = "".join(f"RC-T{i},,GSK-100,PLT-B,SEAL-QRO,,,{TODAY.isoformat()},300,300,0,,SEAL-T{i}\n" for i in range(3))
    _import(analyst, "receipts", rows)
    ev = analyst.get(f"/api/cars/{car['id']}").json()["effectiveness"]
    assert ev["verdict"] == "effective" and ev["after"]["inspected"] == 900
    r = analyst.post(f"/api/cars/{car['id']}/verify", json={"effective": True}).json()
    assert r["stage"] == "closed" and r["effective"] is True and r["steps"][-1]["state"] == "done"
    assert any("fix verified" in a["close_note"] for a in _actions(analyst, car["number"]))
    assert analyst.post(f"/api/cars/{car['id']}/verify", json={"effective": True}).status_code == 409


def test_scar_from_containment(analyst):
    c = _open(analyst, hold=False)
    r = analyst.post(f"/api/containments/{c['id']}/scar", json={"owner": "quinn.sqe", "supplier_contact": "Plant QA"})
    car = r.json()
    assert car["containment_number"] == "CN-0001" and car["part_number"] == "GSK-100" and car["site_code"] == "ACME-MTY"
    assert "ACME-261202" in car["problem"] and car["number"] == "SCAR-0003"
    assert analyst.get(f"/api/containments/{c['id']}").json()["car_number"] == "SCAR-0003"
    assert analyst.post(f"/api/containments/{c['id']}/scar", json={"owner": "quinn.sqe"}).status_code == 409


def test_receipt_lot_numbers_survive_a_reimport_without_them(analyst):
    from test_chain import _import
    _import(analyst, "receipts", "RC-L1,,GSK-100,PLT-A,ACME-MTY,,,2026-12-04,100,0,0,,LOT-X1\n")
    content = "receipt_number,part_number,plant_code,site_code,received_date,qty\nRC-L1,GSK-100,PLT-A,ACME-MTY,2026-12-04,120\n"
    p = analyst.post("/api/imports/receipts/preview", json={"filename": "r.csv", "content": content}).json()
    analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    rs = analyst.get("/api/containments/receipts?part_id=1&site_id=1").json()
    assert [(r["lot_number"], r["qty"]) for r in rs if r["receipt_number"] == "RC-L1"] == [("LOT-X1", 120)]
