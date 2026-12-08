"""Batch 9: planning ahead (stress tests, safety stock, dual sourcing, replay of a past incident)."""
import math
from datetime import timedelta

import pytest
from conftest import TODAY
from test_planning import incident, scenario


def _stress(c, **body):
    r = c.post("/api/planning/stress-tests/preview", json={"outage_days": 14, **body})
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- stress tests

def test_suppliers_one_at_a_time_and_all_together(viewer):
    r = _stress(viewer, kind="suppliers")
    rows = {x["label"]: x for x in r["rows"]}
    assert r["rows"][0]["label"] == "Flexline Hose" and r["rows"][0]["worst"][0]["label"] == "HSE-500@PLT-B"
    assert [x["rank"] for x in r["rows"]] == list(range(1, len(r["rows"]) + 1))
    # a backup outside the target covers: Nashville down alone costs nothing (FLOW-IND ships VLV-400)
    pv = rows["Precision Valve Co."]
    assert pv["parts_affected"] == 1 and pv["parts_covered"] == 1 and pv["revenue_at_risk"] == 0
    # together is worse than any one, and worse than the sum: GSK-100 loses both of its sources
    together = r["together"]
    assert together["revenue_at_risk"] > sum(x["revenue_at_risk"] or 0 for x in r["rows"])
    assert "GSK-100@PLT-A" in [w["label"] for w in together["worst"]]


def test_tier2_stress_matches_the_map(viewer):
    gulf = {x["key"]: x for x in _stress(viewer, kind="tier2")["rows"]}["GULF-HOU"]
    region = viewer.post("/api/chain/region-impact", json={"lat": 29.76, "lon": -95.37, "radius_km": 150,
                                                           "outage_days": 14}).json()
    assert gulf["rank"] == 1 and gulf["revenue_at_risk"] == region["impact"]["revenue_at_risk"]
    assert gulf["indirect_sites"] == region["indirect_sites"]


def test_country_stress_keeps_own_plants_running(viewer):
    us = {x["key"]: x for x in _stress(viewer, kind="countries", targets=["MX"])["rows"]}["MX"]
    assert us["sites"] == ["ACME-MTY", "ACME-SAL", "SEAL-QRO"]
    assert "BRK-200@PLT-A" in [w["label"] for w in us["worst"]]


@pytest.mark.parametrize("body,msg", [({"kind": "suppliers", "targets": ["999"]}, "unknown suppliers"),
                                      ({"kind": "planets"}, ""), ({"kind": "tier2", "outage_days": 0}, "")])
def test_stress_input_checks(analyst, body, msg):
    r = analyst.post("/api/planning/stress-tests/preview", json={"outage_days": 14, **body})
    assert r.status_code == 422 and msg in r.text


def test_saved_runs_compare_with_the_previous_one(analyst, viewer):
    body = {"name": "Top suppliers, two weeks", "kind": "suppliers", "outage_days": 14}
    assert viewer.post("/api/planning/stress-tests", json=body).status_code == 403
    first = analyst.post("/api/planning/stress-tests", json=body).json()
    assert first["previous"] is None and first["created_by"] == "ana.buyer"
    # nothing changed in the data, so the second run equals the first
    second = analyst.post("/api/planning/stress-tests", json={**body, "name": "Repeat"}).json()
    assert second["previous"]["id"] == first["id"]
    assert all(r["previous_revenue_at_risk"] == r["revenue_at_risk"] for r in second["rows"])
    lst = analyst.get("/api/planning/stress-tests").json()
    assert [x["id"] for x in lst] == [second["id"], first["id"]] and lst[0]["worst"] == "Flexline Hose"
    assert analyst.get(f"/api/planning/stress-tests/{first['id']}").json()["rows"] == first["rows"]
    assert analyst.get("/api/audit?entity=stress_test").json()["total"] == 2


# --------------------------------------------------------------------------- safety stock

def test_safety_stock_rules(viewer):
    ss = viewer.get("/api/planning/safety-stock").json()
    by = {(r["part_number"], r["plant_code"]): r for r in ss["items"]}
    vlv = by[("VLV-400", "PLT-A")]
    assert vlv["risk_days"] == 0 and "another approved source" in vlv["risk_basis"]  # FLOW-IND can cover
    assert vlv["lead_time_status"] == "confirmed" and vlv["service_level_pct"] == 98
    stat = vlv["z"] * math.sqrt(vlv["lead_time_days"] * vlv["demand_sd"] ** 2
                                + vlv["demand_per_day"] ** 2 * vlv["lead_time_sd"] ** 2)
    assert vlv["statistical_units"] == pytest.approx(stat, abs=2)
    gsk = by[("GSK-100", "PLT-A")]
    assert gsk["risk_days"] == 14 and "same tier-2" in gsk["risk_basis"]
    assert gsk["status"] == "below" and gsk["goes_short"] and gsk["gap_units"] == gsk["recommended_units"]
    sen = by[("SEN-300", "PLT-B")]  # Sensorix: poor financial health raises the supplier-risk buffer by half
    assert sen["risk_days"] == 21 and "poor financial health" in sen["risk_basis"] and sen["status"] == "ok"
    brk = by[("BRK-200", "PLT-A")]  # single source, no backup, B part
    assert brk["risk_days"] == 7 and brk["gap_units"] == pytest.approx(brk["recommended_units"] - brk["lowest_projected"], abs=1)
    assert ss["counts"]["below"] == sum(1 for r in ss["items"] if r["status"] == "below")
    assert ss["carrying_cost_per_year"] == pytest.approx(sum(r["carrying_cost_per_year"] or 0 for r in ss["items"]), abs=2)
    assert ss["items"][0]["status"] == "below"


# --------------------------------------------------------------------------- dual sourcing

def test_dual_sourcing_ranking_and_steps(viewer):
    ds = viewer.get("/api/planning/dual-sourcing").json()
    order = [(r["part_number"], r["plant_code"]) for r in ds["items"]]
    assert order[0] == ("SEN-300", "PLT-B")
    by = dict(zip(order, ds["items"]))
    sen = by[("SEN-300", "PLT-B")]
    assert sen["level"] == "high" and "Sensorix financial health high" in sen["why"]
    assert sen["steps"][0]["kind"] == "same_tier2" and sen["steps"][0]["site_code"] == "OMNI-SJC"
    gsk = by[("GSK-100", "PLT-A")]  # SEAL-QRO makes it for PLT-B, but mixes its rubber at the same tier-2
    assert [s["kind"] for s in gsk["steps"]] == ["same_tier2", "tier2", "new"]
    assert "outside US" in by[("VLV-400", "PLT-A")]["steps"][0]["text"]
    assert by[("BRK-200", "PLT-A")]["steps"][0]["text"].endswith("no other site on file makes this part")
    assert ds["counts"]["high"] == sum(1 for r in ds["items"] if r["points"] >= 8)


# --------------------------------------------------------------------------- replay

def _seeded(c):
    return next(x for x in c.get("/api/planning/replays").json() if x["title"].startswith("Tornado"))


def test_replay_of_the_seeded_tornado(viewer):
    inc = _seeded(viewer)
    assert inc["status"] == "closed" and inc["scenarios"] == 1 and inc["decisions"] == 1
    r = viewer.get(f"/api/incidents/{inc['id']}/replay").json()
    site = r["sites"][0]
    assert site["late_days"] == 6 and site["first_receipt_after_start"] > site["actual_restart"]
    part = r["parts"][0]
    opts = {o["key"]: o for o in part["options"]}
    assert opts["r0"]["chosen"] and not opts["outage"]["chosen"]
    assert (opts["r0"]["planned_peak_backlog"], opts["r0"]["replayed_peak_backlog"]) == (600, 800)
    assert (opts["outage"]["planned_peak_backlog"], opts["outage"]["replayed_peak_backlog"]) == (800, 1200)
    assert part["units_avoided"] == 400 and "800 short at the peak, against 600 planned" in part["verdict"]
    assert r["response_hours"]["approval"] == 27.5
    assert any("over the 8 h target" in x for x in r["lessons"])
    ats = [e["at"] for e in r["timeline"]]
    assert ats == sorted(ats) and r["timeline"][-1]["what"] == "Incident closed"


def test_replay_with_the_planned_date_changes_nothing(analyst):
    inc = _seeded(analyst)
    r = analyst.post(f"/api/incidents/{inc['id']}/actuals",
                     json={"sites": [{"site_id": analyst.get(f"/api/incidents/{inc['id']}").json()["site_id"],
                                      "actual_restart_date": inc["expected_restart_date"]}]}).json()
    for o in r["parts"][0]["options"]:
        assert o["replayed_peak_backlog"] == o["planned_peak_backlog"]
        assert o["replayed_total_cost"] == o["planned_total_cost"]
    assert analyst.get("/api/audit?entity=incident&action=record_actuals").json()["total"] == 1


def test_recording_actuals_and_closing(analyst, viewer):
    inc = incident(analyst, start_date=(TODAY - timedelta(days=10)).isoformat(),
                   expected_restart_date=(TODAY - timedelta(days=4)).isoformat())
    scenario(analyst, inc, save=True, start_date=(TODAY - timedelta(days=10)).isoformat())
    r = analyst.get(f"/api/incidents/{inc['id']}/replay").json()
    assert not r["actuals_known"] and any(x.startswith("Record when ACME-MTY") for x in r["lessons"])
    url = f"/api/incidents/{inc['id']}/actuals"
    sid = inc["site_id"]
    assert viewer.post(url, json={"sites": [{"site_id": sid}]}).status_code == 403
    for d, msg in ((TODAY + timedelta(days=1), "future"), (TODAY - timedelta(days=11), "before the incident")):
        bad = analyst.post(url, json={"sites": [{"site_id": sid, "actual_restart_date": d.isoformat()}]})
        assert bad.status_code == 422 and msg in bad.text
    assert analyst.post(url, json={"sites": [{"site_id": 9999, "actual_restart_date": None}]}).status_code == 422
    r = analyst.post(url, json={"sites": [{"site_id": sid, "actual_restart_date": (TODAY - timedelta(days=1)).isoformat()}]}).json()
    assert r["actuals_known"] and r["sites"][0]["late_days"] == 3
    assert r["parts"][0]["verdict"] == "No decision was recorded from this scenario."
    analyst.patch(f"/api/incidents/{inc['id']}", json={"status": "closed"})
    assert analyst.get(f"/api/incidents/{inc['id']}/replay").json()["timeline"][-1]["what"] == "Incident closed"
    analyst.patch(f"/api/incidents/{inc['id']}", json={"status": "open"})  # reopening clears the close time
    assert analyst.get(f"/api/incidents/{inc['id']}/replay").json()["response_hours"]["to_close"] is None
