"""Batch 8: outside risk signals (alerts, financial health, country risk, commodity prices)."""
from datetime import timedelta

import pytest
from conftest import TODAY
from test_chain import _import


def _alerts(c, status="active"):
    return {a["ref"]: a for a in c.get(f"/api/signals/alerts?status={status}").json()}


def _actions(c, source):
    return [a for a in c.get(f"/api/actions?status=all&source={source}&limit=200").json()["items"]]


# --------------------------------------------------------------------------- alerts

def test_overview_counts(analyst):
    o = analyst.get("/api/signals").json()
    assert o["counts"] == {"alerts_new": 5, "alerts_exposed": 4, "financial_high": 1, "financial_medium": 2,
                           "countries_high": 0, "commodities_up": 2}
    assert analyst.get("/api/summary").json()["counts"]["alerts_new"] == 5


def test_alert_exposure_direct_tier2_country_and_none(analyst):
    a = _alerts(analyst)
    hou = a["WX-HOU-01"]["exposure"]
    # no tier-1 site inside, but four of them buy compound from Gulf Elastomers in Houston
    assert hou["relevance"] == "tier2" and hou["sites"] == []
    assert hou["indirect_sites"] == ["ACME-MTY", "FLEX-ELP", "NORTH-AKR", "SEAL-QRO"]
    assert hou["tier2"] == ["Gulf Elastomers"] and hou["parts_short"] == 1
    assert hou["nearest_site"] == {"code": "ACME-MTY", "km": 665}
    assert hou["customers"] and hou["revenue_at_risk"] > 0
    pen = a["FL-PEN-02"]["exposure"]
    assert pen["relevance"] == "direct" and pen["sites"] == ["SENS-PEN"] and pen["parts_short"] == 0  # 47 days of cover
    tw = a["WX-TW-04"]["exposure"]  # a country alert, no coordinates
    assert tw["where"] == "in TW" and tw["indirect_sites"] == ["OMNI-SJC", "SENS-PEN"]
    far = a["FR-RTM-05"]["exposure"]
    assert far["relevance"] == "none" and far["nearest_site"]["km"] > 5000
    # exposed first, then by severity and revenue; the Rotterdam fire is last
    assert list(a)[-1] == "FR-RTM-05" and list(a)[:2] == ["FL-PEN-02", "ST-QRO-03"]
    detail = analyst.get(f"/api/signals/alerts/{a['WX-HOU-01']['id']}").json()["detail"]
    assert detail["outage_days"] == 6 and detail["affected"][0]["part_number"] == "GSK-100"


def test_triage(analyst, viewer):
    a = _alerts(analyst)["FR-RTM-05"]
    url = f"/api/signals/alerts/{a['id']}"
    assert viewer.post(url + "/review", json={}).status_code == 403
    assert analyst.post(url + "/dismiss", json={"note": "no"}).status_code == 422
    r = analyst.post(url + "/dismiss", json={"note": "No supplier within 5,000 km"}).json()
    assert r["status"] == "dismissed" and r["reviewed_by"] == "ana.buyer"
    assert "FR-RTM-05" not in _alerts(analyst) and "FR-RTM-05" in _alerts(analyst, "dismissed")
    assert analyst.post(url + "/reopen", json={}).json()["status"] == "new"
    assert analyst.post(url + "/review", json={"note": "Watching"}).json()["status"] == "reviewed"
    assert analyst.post(url + "/explode", json={}).status_code == 404
    audit = {x["action"] for x in analyst.get("/api/audit?entity=alert").json()["items"]}
    assert {"dismiss", "reopen", "review"} <= audit


def test_alert_opens_an_incident_for_every_affected_site(analyst):
    a = _alerts(analyst)
    r = analyst.post(f"/api/signals/alerts/{a['WX-HOU-01']['id']}/incident")
    assert r.status_code == 200, r.text
    inc = analyst.get(f"/api/incidents/{r.json()['incident_id']}").json()
    assert [s["site_code"] for s in inc["sites"]] == ["ACME-MTY", "FLEX-ELP", "NORTH-AKR", "SEAL-QRO"]
    assert inc["start_date"] == (TODAY + timedelta(days=2)).isoformat()
    assert inc["expected_restart_date"] == (TODAY + timedelta(days=8)).isoformat()
    assert "WX-HOU-01" in inc["notes"] and "Gulf Elastomers" in inc["notes"]
    assert _alerts(analyst, "incident")["WX-HOU-01"]["incident_id"] == inc["id"]
    assert analyst.post(f"/api/signals/alerts/{a['WX-HOU-01']['id']}/incident").status_code == 409
    assert analyst.post(f"/api/signals/alerts/{a['WX-HOU-01']['id']}/review", json={}).status_code == 409
    r = analyst.post(f"/api/signals/alerts/{a['FR-RTM-05']['id']}/incident")
    assert r.status_code == 422 and "no supplier site" in r.text


def test_alert_import_checks_and_reimport_keeps_triage(analyst):
    rows = ("BAD-1,flood,No place,,,,,,,high,2026-12-06,3\n"
            "BAD-2,flood,No radius,,,10,10,,,high,2026-12-06,3\n"
            "BAD-3,flood,Too long,,,10,10,50,,high,2026-12-06,500\n")
    content = analyst.get("/api/imports/templates/alerts").text + rows
    p = analyst.post("/api/imports/alerts/preview", json={"filename": "a.csv", "content": content}).json()
    errs = " | ".join(e for r in p["rows"] for e in r["errors"])
    assert "give a location" in errs and "radius_km: required" in errs and "expected_days" in errs
    a = _alerts(analyst)["FL-PEN-02"]
    analyst.post(f"/api/signals/alerts/{a['id']}/review", json={"note": "Supplier says ground floor only"})
    _import(analyst, "alerts", "FL-PEN-02,flood,Flooding in Penang worsens,News,,5.36,100.31,60,,high,2026-12-05,8\n")
    a = _alerts(analyst)["FL-PEN-02"]
    assert (a["status"], a["severity"], a["radius_km"], a["note"]) == ("reviewed", "high", 60, "Supplier says ground floor only")


# --------------------------------------------------------------------------- financial health

def test_financial_flags_exposure_and_actions(analyst):
    fin = {f["supplier"]: f for f in analyst.get("/api/signals").json()["financial"]}
    sx = fin["Sensorix"]
    assert sx["level"] == "high" and sx["sole_source"] == ["SEN-300@PLT-B"]  # Omni is only conditional
    assert {f["key"] for f in sx["flags"]} == {"going_concern", "default_prob", "rating", "downgrade"}
    acme = fin["Acme Seals & Stampings"]
    assert acme["level"] == "medium" and "Down 2 notches (BB → B+)" in [f["label"] for f in acme["flags"]]
    assert fin["Flexline Hose"]["level"] == "unknown" and fin["Northline Gaskets"]["level"] == "none"
    assert list(fin)[0] == "Sensorix"
    acts = [a for a in _actions(analyst, "financial") if a["status"] == "open"]
    assert len(acts) == 1 and "Sensorix" in acts[0]["title"] and acts[0]["owner"] == "quinn.sqe"
    prof = analyst.get(f"/api/suppliers/{sx['supplier_id']}").json()["financial"]
    assert prof["latest"]["rating"] == "CCC+" and len(prof["history"]) == 2
    # a recovery closes the action itself
    _import(analyst, "financials", f"SENSX,{TODAY.isoformat()},CreditView (synthetic),B,1.0,no,no,Refinanced\n")
    acts = _actions(analyst, "financial")
    assert all(a["status"] == "done" for a in acts) and "no longer high risk" in acts[0]["close_note"]


def test_financial_import_checks(analyst):
    content = analyst.get("/api/imports/templates/financials").text + "ACME,2026-12-01,,ZZZ,150,,,\n"
    p = analyst.post("/api/imports/financials/preview", json={"filename": "f.csv", "content": content}).json()
    errs = " | ".join(p["rows"][0]["errors"])
    assert "AAA..D" in errs and "default_prob_pct" in errs


# --------------------------------------------------------------------------- country risk

def test_country_exposure_tariff_and_sanctions(analyst):
    cs = {c["country"]: c for c in analyst.get("/api/signals").json()["countries"]}
    mx = cs["MX"]
    assert mx["level"] == "medium" and mx["sites"] == ["ACME-MTY", "ACME-SAL", "SEAL-QRO"]
    assert mx["only_from_here"] == ["BRK-200@PLT-A"] and mx["change"]["tariff_pct"] == 10
    assert mx["tariff_cost_per_year"] == pytest.approx(mx["spend_per_year"] * 0.10, abs=1)
    assert cs["TW"]["sites"] == [] and cs["TW"]["tier2"] == ["Formosa Microdevices"]
    assert cs["US"]["level"] == "low"
    _import(analyst, "country_risk", f"MY,{TODAY.isoformat()},4,4,0,yes,Export controls on sensor dies\n")
    cs = {c["country"]: c for c in analyst.get("/api/signals").json()["countries"]}
    assert cs["MY"]["level"] == "high" and list(cs)[0] == "MY"
    acts = [a for a in _actions(analyst, "country") if a["status"] == "open"]
    assert len(acts) == 1 and "SENS-PEN" in acts[0]["title"]
    content = analyst.get("/api/imports/templates/country_risk").text + "MX,2026-12-01,6,,-1,,\n"
    p = analyst.post("/api/imports/country_risk/preview", json={"filename": "c.csv", "content": content}).json()
    errs = " | ".join(p["rows"][0]["errors"])
    assert "overall" in errs and "tariff_pct" in errs


# --------------------------------------------------------------------------- commodities

def test_commodity_trends_and_part_cost(analyst):
    o = analyst.get("/api/signals").json()
    tr = {c["commodity"]: c for c in o["commodities"]}
    assert tr["EPDM rubber"]["change_90d_pct"] == 20.4 and tr["EPDM rubber"]["level"] == "high"
    assert tr["Steel HRC"]["level"] == "medium" and tr["Nylon PA66"]["change_90d_pct"] < 0
    assert len(tr["EPDM rubber"]["series"]) == 26
    gsk = [p for p in o["part_commodities"] if p["part_number"] == "GSK-100"][0]
    # 0.12 kg x (2.95 - 2.45) USD/kg = $0.06 more per gasket, 1.5% of its $4.10 cost
    assert (gsk["cost_change_per_unit"], gsk["pct_of_unit_cost"]) == (0.06, 1.5)
    assert gsk["cost_change_per_day"] == pytest.approx(0.06 * gsk["demand_per_day"], abs=0.01)
    hse = [p for p in o["part_commodities"] if p["part_number"] == "HSE-500"][0]
    assert hse["cost_change_per_unit"] == pytest.approx(0.45 * 0.5 * 0.8, abs=1e-4)  # 80% pass-through
    part = analyst.get(f"/api/parts/{gsk['part_id']}?plant_id=1").json()
    assert [c["commodity"] for c in part["commodities"]] == ["EPDM rubber"]
    content = analyst.get("/api/imports/templates/part_commodities").text + "GSK-100,Steel HRC,0,150\n"
    p = analyst.post("/api/imports/part_commodities/preview", json={"filename": "p.csv", "content": content}).json()
    errs = " | ".join(p["rows"][0]["errors"])
    assert "qty_per_unit" in errs and "passthrough_pct" in errs
