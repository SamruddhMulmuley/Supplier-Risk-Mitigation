"""Batch 4: suggested risk with reasoned overrides, review dates, actions from certificates and
reviews, on-time delivery against commitment and request inside a tolerance window."""
from datetime import date, timedelta
from types import SimpleNamespace as NS

from conftest import TODAY

from app import evaluation as EV

DIMS = ["operational", "quality", "concentration", "financial", "compliance", "cybersecurity", "continuity"]


def dims(**over):
    return {d: {"score": over.get(d, 2), "confidence": "medium", "evidence": ""} for d in DIMS}


def _sup(client_as, code):
    return next(s for s in client_as.get("/api/suppliers").json() if s["code"] == code)


def _actions(client_as, status="all", **kw):
    q = "&".join(f"{k}={v}" for k, v in kw.items())
    return client_as.get(f"/api/actions?status={status}&limit=200&{q}").json()["items"]


def _import(client_as, entity, rows):
    content = client_as.get(f"/api/imports/templates/{entity}").text + "".join(r + "\n" for r in rows)
    p = client_as.post(f"/api/imports/{entity}/preview", json={"filename": "t.csv", "content": content}).json()
    r = client_as.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- suggested risk (pure)

def test_suggest_bands_and_floors():
    assert EV.suggest_risk(dims())["suggested_risk"] == "medium"  # all 2 -> 2.0: medium starts at 2.0
    assert EV.suggest_risk(dims(**{d: 1 for d in DIMS}))["suggested_risk"] == "low"
    s = EV.suggest_risk(dims(operational=4, quality=4, continuity=4, concentration=3, financial=3,
                             compliance=3, cybersecurity=3))
    assert s["score"] == round((4 * 1.5 * 3 + 3 * 4) / 8.5, 2) and s["suggested_risk"] == "high"
    assert EV.suggest_risk(dims(**{d: 4 for d in DIMS}))["suggested_risk"] == "critical"
    # one 5 is never averaged away; two make it critical
    one = EV.suggest_risk(dims(**{**{d: 1 for d in DIMS}, "compliance": 5}))
    assert one["band_by_average"] == "low" and one["suggested_risk"] == "high" and "compliance" in one["floor"]
    two = EV.suggest_risk(dims(**{**{d: 1 for d in DIMS}, "compliance": 5, "financial": 5}))
    assert two["suggested_risk"] == "critical"
    assert one["drivers"][0]["dimension"] == "compliance"


def test_seeded_scores_match_their_final_risk_except_the_override(analyst):
    items = analyst.get("/api/assessments").json()["items"]
    by = {i["supplier_name"]: i for i in items}
    assert all(i["suggested_risk"] == i["assessed_risk"] for n, i in by.items() if n != "Sensorix")
    s = by["Sensorix"]
    assert s["overridden"] and s["suggested_risk"] == "high" and s["assessed_risk"] == "critical"
    assert "lapsed IATF" in s["override_reason"]


# --------------------------------------------------------------------------- assessments API

def test_suggest_endpoint_validates(viewer):
    r = viewer.post("/api/assessments/suggest", json={"dimensions": dims(quality=5)})
    assert r.status_code == 200 and r.json()["suggested_risk"] == "high"
    assert viewer.post("/api/assessments/suggest", json={"dimensions": {"quality": {"score": 3}}}).status_code == 422
    assert viewer.post("/api/assessments/suggest", json={"dimensions": dims(quality=9)}).status_code == 422


def test_override_needs_a_reason_and_is_audited(analyst):
    sid = _sup(analyst, "FLEX")["id"]
    base = {"supplier_id": sid, "assessed_on": TODAY.isoformat(), "dimensions": dims(),
            "evidence_confidence": "medium"}
    # matches the suggestion (medium): no reason needed
    r = analyst.post("/api/assessments", json={**base, "assessed_risk": "medium"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["suggested_risk"] == "medium" and not a["overridden"] and a["override_reason"] is None
    assert a["next_review_due"] == (TODAY + timedelta(days=365)).isoformat()
    # different from the suggestion: refused without a real reason
    for reason in (None, "", "too short"):
        r = analyst.post("/api/assessments", json={**base, "assessed_risk": "high", "override_reason": reason})
        assert r.status_code == 422 and "suggested risk (medium)" in r.json()["detail"]
    r = analyst.post("/api/assessments", json={**base, "assessed_risk": "high",
                                              "override_reason": "Hose recall at the customer last month"})
    assert r.status_code == 200 and r.json()["overridden"]
    assert r.json()["next_review_due"] == (TODAY + timedelta(days=180)).isoformat()
    log = [x for x in analyst.get("/api/audit?limit=200").json()["items"] if x["entity"] == "assessment"]
    assert log[0]["details"]["suggested_risk"] == "medium" and log[0]["details"]["assessed_risk"] == "high"
    assert log[0]["details"]["override_reason"].startswith("Hose recall")


def test_review_date_may_be_earlier_not_later(analyst, viewer):
    sid = _sup(analyst, "FLEX")["id"]
    base = {"supplier_id": sid, "assessed_on": TODAY.isoformat(), "dimensions": dims(),
            "evidence_confidence": "medium", "assessed_risk": "medium"}
    late = (TODAY + timedelta(days=400)).isoformat()
    assert analyst.post("/api/assessments", json={**base, "next_review_due": late}).status_code == 422
    assert analyst.post("/api/assessments", json={**base, "next_review_due": TODAY.isoformat()}).status_code == 422
    early = (TODAY + timedelta(days=60)).isoformat()
    r = analyst.post("/api/assessments", json={**base, "next_review_due": early})
    assert r.status_code == 200 and r.json()["next_review_due"] == early and r.json()["review_date_set"]
    assert viewer.post("/api/assessments", json=base).status_code == 403


def test_review_status_on_suppliers(analyst):
    s = {x["code"]: x for x in analyst.get("/api/suppliers").json()}
    assert s["SENSX"]["review_status"] == "overdue" and s["SENSX"]["next_review_due"] == "2026-11-25"
    assert s["PRECV"]["review_status"] == "due_soon" and s["PRECV"]["days_to_review"] == 15
    assert s["NORTH"]["review_status"] == "ok"
    assert s["FLEX"]["review_status"] == "never"
    prof = analyst.get(f"/api/suppliers/{s['SENSX']['id']}").json()
    assert prof["review"]["review_status"] == "overdue" and prof["review_policy_days"]["critical"] == 90


# --------------------------------------------------------------------------- actions

def test_seeded_system_actions(analyst):
    acts = _actions(analyst, "open")
    by_src = {}
    for a in acts:
        by_src.setdefault(a["source"], []).append(a)
    certs = {a["title"] for a in by_src["certificate"]}
    assert any("ISO-55120 at FLOW-IND (expires 2026-12-25)" in t for t in certs)
    assert any("IATF-2201-MY at SENS-PEN (expired" in t for t in certs)
    iso = next(a for a in by_src["certificate"] if "ISO-55120" in a["title"])
    assert iso["due_date"] == "2026-12-11"  # 14 days before expiry
    reviews = {a["supplier_name"]: a for a in by_src["reassessment"]}
    assert set(reviews) == {"Sensorix", "Precision Valve Co."}
    assert reviews["Sensorix"]["overdue"] and reviews["Sensorix"]["owner"] == "quinn.sqe"
    firsts = {a["supplier_name"] for a in by_src["first_assessment"]}
    assert firsts == {"Sealtec Industrial", "Flowcore Controls"}  # A-part suppliers with no assessment
    assert "Flexline Hose" not in firsts  # supplies no A-critical part
    assert not [a for a in _actions(analyst, "done") if a["created_by"] == "system"]


def test_refresh_is_idempotent(analyst):
    before = len(_actions(analyst, "all"))
    r1 = analyst.post("/api/exceptions/refresh").json()
    r2 = analyst.post("/api/exceptions/refresh").json()
    assert r1["actions_created"] == r2["actions_created"] == 0 == r2["actions_closed"]
    assert len(_actions(analyst, "all")) == before


def test_new_assessment_closes_review_and_first_actions(analyst):
    for code, src in (("SENSX", "reassessment"), ("SEALTEC", "first_assessment")):
        sid = _sup(analyst, code)["id"]
        assert [a for a in _actions(analyst, "open", supplier_id=sid) if a["source"] == src]
        r = analyst.post("/api/assessments", json={"supplier_id": sid, "assessed_on": TODAY.isoformat(),
                                                  "dimensions": dims(), "evidence_confidence": "high",
                                                  "assessed_risk": "medium"})
        assert r.status_code == 200, r.text
        assert not [a for a in _actions(analyst, "open", supplier_id=sid) if a["source"] == src]
        done = [a for a in _actions(analyst, "done", supplier_id=sid) if a["source"] == src]
        assert done[0]["closed_by"] == "system" and f"{TODAY.isoformat()}" in done[0]["close_note"]


def test_certificate_renewal_closes_action(analyst):
    iso = next(a for a in _actions(analyst, "open", source="certificate") if "ISO-55120" in a["title"])
    # same certificate re-imported with a new expiry date
    _import(analyst, "qualification", ["FLOW-IND,,ISO9001,ISO-55120,,2026-12-20,2029-12-20,valid"])
    done = next(a for a in _actions(analyst, "done") if a["id"] == iso["id"])
    assert done["closed_by"] == "system" and "renewed" in done["close_note"] and "2029-12-20" in done["close_note"]
    # the lapsed IATF is superseded by a new certificate with a new reference
    iatf = next(a for a in _actions(analyst, "open", source="certificate") if "IATF-2201-MY" in a["title"])
    _import(analyst, "qualification", ["SENS-PEN,,IATF16949,IATF-3300-MY,,2026-12-01,2029-12-01,valid"])
    done = next(a for a in _actions(analyst, "done") if a["id"] == iatf["id"])
    assert "Superseded by IATF-3300-MY" in done["close_note"]
    # a certificate coming into the 60-day window opens a new action on import
    _import(analyst, "qualification", ["NORTH-AKR,,ISO14001,ENV-1,,2024-01-01,2027-01-20,valid"])
    assert any("ENV-1 at NORTH-AKR" in a["title"] for a in _actions(analyst, "open", source="certificate"))


def test_action_workflow_and_permissions(analyst, viewer):
    sid = _sup(analyst, "ACME")["id"]
    body = {"supplier_id": sid, "title": "Visit Monterrey line", "owner": "quinn.sqe",
            "due_date": (TODAY + timedelta(days=9)).isoformat()}
    assert viewer.post("/api/actions", json=body).status_code == 403
    assert analyst.post("/api/actions", json={**body, "owner": "nobody"}).status_code == 400
    a = analyst.post("/api/actions", json=body).json()
    assert a["source"] == "manual" and a["created_by"] == "ana.buyer" and a["days_to_due"] == 9
    url = f"/api/actions/{a['id']}"
    assert analyst.post(f"{url}/assign", json={"owner": "raj.planner"}).json()["owner"] == "raj.planner"
    assert analyst.post(f"{url}/reschedule", json={"due_date": "2026-12-30"}).status_code == 400  # reason needed
    r = analyst.post(f"{url}/reschedule", json={"due_date": "2026-12-30", "note": "Plant closed for audit"})
    assert r.json()["due_date"] == "2026-12-30"
    assert analyst.post(f"{url}/complete", json={"note": ""}).status_code == 400
    r = analyst.post(f"{url}/complete", json={"note": "Visited; line OK"})
    assert r.json()["status"] == "done" and r.json()["closed_by"] == "ana.buyer"
    assert analyst.post(f"{url}/complete", json={"note": "again"}).status_code == 409
    kinds = [x["action"] for x in analyst.get("/api/audit?limit=200").json()["items"] if x["entity"] == "action"]
    assert {"create", "assign", "reschedule", "complete"} <= set(kinds)
    prof = analyst.get(f"/api/suppliers/{sid}").json()
    assert any(h["entity"] == "action" for h in prof["history"])


def test_manually_closed_system_action_is_not_reopened(analyst):
    a = next(a for a in _actions(analyst, "open", source="first_assessment"))
    analyst.post(f"/api/actions/{a['id']}/complete", json={"note": "Assessment booked for January"})
    analyst.post("/api/exceptions/refresh")
    assert not [x for x in _actions(analyst, "open", source="first_assessment") if x["supplier_id"] == a["supplier_id"]]


def test_summary_and_digest_show_my_actions(client):
    from conftest import as_user
    q = as_user(client, "quinn.sqe")
    c = q.get("/api/summary").json()
    # 4 from supplier evaluation + 2 corrective-action stages (SCAR-0001's root cause is overdue)
    # + 1 financial-health review (Sensorix: going-concern warning)
    # + 1 chase escalation (Sensorix has not confirmed PO-8800/1 after three reminders)
    # + 1 compliance question (Sensorix: possible forced-labour list match)
    assert c["counts"]["my_actions"] == 9 and c["counts"]["my_overdue_actions"] == 2
    d = q.get("/api/digest").json()
    assert d["counts"]["actions_overdue"] == 2 and all(a["owner"] == "quinn.sqe" for a in d["actions"])
    assert "Reassess Sensorix" in q.get("/api/digest/preview").text


# --------------------------------------------------------------------------- on-time delivery

def test_on_time_rules_pure():
    d = date(2026, 12, 1)
    rows = [NS(received_date=d + timedelta(days=k), commit_date=d, requested_date=d - timedelta(days=2))
            for k in (-5, -1, 0, 1, 2)] + [NS(received_date=d, commit_date=None, requested_date=None)]
    strict = EV.on_time(rows, "commit_date", None, 0)
    assert (strict["on_time"], strict["late"], strict["early"], strict["lines"], strict["excluded"]) == (3, 2, 0, 5, 1)
    window = EV.on_time(rows, "commit_date", 3, 1)  # -5 too early, +2 too late
    assert (window["on_time"], window["early"], window["late"], window["pct"]) == (3, 1, 1, 60.0)
    req = EV.on_time(rows, "requested_date", None, 0)  # requested two days earlier: only -5 makes it
    assert (req["on_time"], req["late"]) == (1, 4)
    assert EV.on_time([], "commit_date", None, 0)["pct"] is None


def test_tolerance_changes_otd_and_is_audited(analyst, viewer):
    sid = _sup(analyst, "FLEX")["id"]
    m0 = analyst.get(f"/api/suppliers/{sid}").json()["metrics"]["current"]
    assert m0["otd_request_denominator"] > 0 and m0["otd_request_pct"] <= m0["otd_pct"]
    assert viewer.patch(f"/api/suppliers/{sid}", json={"otd_late_days": 3}).status_code == 403
    assert analyst.patch(f"/api/suppliers/{sid}", json={"otd_late_days": 31}).status_code == 422
    assert analyst.patch(f"/api/suppliers/{sid}", json={"otd_late_days": None}).status_code == 422
    r = analyst.patch(f"/api/suppliers/{sid}", json={"otd_late_days": 6})
    assert r.json()["changed"] == ["otd_late_days"]
    prof = analyst.get(f"/api/suppliers/{sid}").json()
    m = prof["metrics"]
    assert m["tolerance"] == {"early_days": None, "late_days": 6}
    assert m["current"]["otd_pct"] == 100.0 and m["current"]["otd_late"] == 0  # seeded lateness is 1-6 days
    assert prof["otd_late_days"] == 6
    assert _sup(analyst, "FLEX")["otd_pct"] == 100.0
    h = [x for x in prof["history"] if x["entity"] == "supplier"][0]
    assert h["details"]["changes"]["otd_late_days"] == {"from": 0, "to": 6}
    # an early limit counts very early arrivals as misses
    analyst.patch(f"/api/suppliers/{sid}", json={"otd_early_days": 0})
    assert analyst.get(f"/api/suppliers/{sid}").json()["metrics"]["tolerance"]["early_days"] == 0


def test_receipts_import_requested_date(analyst):
    sid = _sup(analyst, "NORTH")["id"]
    before = analyst.get(f"/api/suppliers/{sid}").json()["metrics"]["current"]
    rows = ["RC-90001,PO-X1,GSK-100,PLT-B,NORTH-AKR,2026-11-01,2026-12-01,2026-12-02,100,0,0,2026-11-28",
            "RC-90002,PO-X2,GSK-100,PLT-B,NORTH-AKR,2026-11-01,2026-12-01,2026-12-01,100,0,0,"]
    _import(analyst, "receipts", rows)
    after = analyst.get(f"/api/suppliers/{sid}").json()["metrics"]["current"]
    assert after["otd_denominator"] == before["otd_denominator"] + 2
    assert after["otd_late"] == before["otd_late"] + 1
    assert after["otd_request_denominator"] == before["otd_request_denominator"] + 1  # one row had no request
    assert after["otd_request_excluded"] == before["otd_request_excluded"] + 1
    assert after["otd_request_late"] == before["otd_request_late"] + 1
