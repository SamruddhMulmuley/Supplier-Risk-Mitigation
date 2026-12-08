"""Batch 14: AI assistance - plain-English questions, incident summaries, suggested responses,
late-PO prediction. All worked out inside the app with fixed rules."""
from datetime import date, timedelta
from types import SimpleNamespace

from conftest import TODAY
from test_api import gasket_outage, ids

from app import assist as A


def _ask(c, q):
    r = c.post("/api/assist/ask", json={"question": q})
    assert r.status_code == 200, r.text
    return r.json()


# =========================================================================== ask in plain English

def test_which_plants_run_short_next_week_and_why(analyst, viewer):
    d = _ask(viewer, "Which plants run short next week and why?")  # read-only: every role can ask
    assert d["intent"] == "shortages" and d["understood"][0] == "Next week (Mon, Dec 7 to Sun, Dec 13)"
    rows = {(r["part_number"], r["plant_code"]): r for r in d["rows"]}
    assert set(rows) == {("CLP-600", "PLT-B"), ("HSE-500", "PLT-B"), ("GSK-100", "PLT-B")}
    for r in d["rows"]:  # every row is short during the week and says why
        assert date(2026, 12, 7) <= date.fromisoformat(r["short_in_window_from"]) <= date(2026, 12, 13)
        assert r["why"] and r["why_text"]
    # the reasons come from the records: the pushed-out PO, the demand jump, the missing stock count
    assert any("PO-7710/1 commitment moved" in w for w in rows[("HSE-500", "PLT-B")]["why"])
    assert any(w.startswith("Demand up 300") for w in rows[("GSK-100", "PLT-B")]["why"])
    assert rows[("CLP-600", "PLT-B")]["why"][0] == "No stock count on record: counted as zero"
    assert d["answer"].startswith("3 part/plant combinations run short next week") and "PLT-B" in d["answer"]
    # with no stock count the answer says the shortage may not be real
    assert "CLP-600 @ PLT-B: may be short (no stock count on record" in d["answer"]
    assert rows[("CLP-600", "PLT-B")]["data_gap"] is True and rows[("HSE-500", "PLT-B")]["data_gap"] is False
    # same projection as the Parts page
    part = analyst.get(f"/api/parts/{rows[('HSE-500', 'PLT-B')]['part_id']}?plant_id={rows[('HSE-500', 'PLT-B')]['plant_id']}").json()
    assert part["projection"]["first_shortage_date"] == rows[("HSE-500", "PLT-B")]["first_shortage_date"]


def test_questions_understand_plants_parts_suppliers_and_time(analyst):
    d = _ask(analyst, "which plants run short in the next 3 weeks at Dayton")
    assert d["understood"] == ["Next 21 days", "Plant PLT-A"]
    assert {r["plant_code"] for r in d["rows"]} == {"PLT-A"} and d["rows"]
    d = _ask(analyst, "What happens with the gaskets?")
    assert d["intent"] == "part" and {r["plant_code"] for r in d["rows"]} == {"PLT-A", "PLT-B"}
    d = _ask(analyst, "How is Sensorix doing?")
    assert d["intent"] == "supplier" and d["rows"][0]["supplier"] == "Sensorix" and d["rows"][0]["otd"] == 92.3
    assert _ask(analyst, "What is waiting for my approval?")["intent"] == "decisions"
    assert _ask(analyst, "What should I work on today?")["intent"] == "my_work"
    d = _ask(analyst, "what is the meaning of life")
    assert d["intent"] == "unknown" and d["suggestions"] == A.EXAMPLES and not d["rows"]
    assert analyst.post("/api/assist/ask", json={"question": " "}).status_code == 422
    assert analyst.post("/api/assist/ask", json={"question": "x" * 301}).status_code == 422
    assert analyst.post("/api/assist/ask", json={"question": "hi there", "model": "x"}).status_code == 422


def test_time_windows():
    sat = date(2026, 12, 5)
    w = lambda q: A._window(q, sat, 14)[:3]  # noqa: E731
    assert w("next week") == (date(2026, 12, 7), date(2026, 12, 13), "Next week (Mon, Dec 7 to Sun, Dec 13)")
    assert w("this week")[:2] == (sat, date(2026, 12, 6))
    assert w("in the next two weeks")[:2] == (sat, date(2026, 12, 18))
    assert w("within 10 days")[1] == date(2026, 12, 14)
    assert w("by 2026-12-20")[1] == date(2026, 12, 20)
    assert w("tomorrow")[:2] == (date(2026, 12, 6), date(2026, 12, 6))
    assert w("over the next 6 months")[1] == sat + timedelta(days=A.MAX_WINDOW_DAYS - 1)  # capped
    assert w("anything")[2] == "Next 14 days"


# =========================================================================== late POs

def test_late_po_prediction(analyst, viewer):
    out = viewer.get("/api/assist/late-pos").json()
    by = {x["ref"]: x for x in out["items"]}
    assert [x["probability"] for x in out["items"]] == sorted((x["probability"] for x in out["items"]), reverse=True)
    late = by["PO-4470/1"]  # committed Dec 3, not received: already late
    assert late["probability"] == 1.0 and late["status"] == "overdue" and late["band"] == "high"
    hose = by["PO-7710/1"]  # FLEX-ELP: 9 of 26 late, and this line was pushed out once
    assert hose["band"] == "medium" and hose["history"] == {"lines": 26, "late": 9}
    assert any("pushed out 1 time" in r for r in hose["reasons"])
    assert hose["effect"]["text"]  # what a slip would do at the plant
    assert by["PO-5300/1"]["band"] == "low"  # Precision Valve: 0 of 24 late
    assert by["PO-4488/1"]["in_transit"] and by["PO-4488/1"]["probability"] < by["PO-4512/1"]["probability"]
    bt = out["backtest"]
    assert bt["lines"] > 100 and bt["brier"] <= bt["brier_baseline"] and bt["flagged_late_pct"] > bt["low_late_pct"]
    assert viewer.get("/api/assist/late-pos?band=high").json()["items"][0]["ref"] == "PO-4470/1"
    assert viewer.get("/api/assist/late-pos?band=x").status_code == 422

    # a site that goes down: its open lines (not already shipped) become near-certain
    gasket_outage(analyst)
    by = {x["ref"]: x for x in viewer.get("/api/assist/late-pos").json()["items"]}
    assert by["PO-4512/1"]["probability"] >= 0.95 and "ACME-MTY is down" in by["PO-4512/1"]["reasons"][0]
    assert by["PO-4512/1"]["predicted_dock_date"] >= "2026-12-17"  # usable again after restart + 2 days
    assert by["PO-4488/1"]["probability"] < 0.5  # in transit: already left the site


def test_late_rate_is_smoothed_toward_the_average():
    t = date(2026, 12, 5)
    rec = lambda site, days_ago, late: SimpleNamespace(  # noqa: E731
        site_id=site, commit_date=t - timedelta(days=days_ago), received_date=t - timedelta(days=days_ago - late))
    rows = [rec(1, 10 + k, 0) for k in range(2)] + [rec(2, 10 + k, 3 if k % 2 else 0) for k in range(40)]
    st, g, gd = A._stats(rows, {}, t)
    assert 0 < st[1]["rate"] < g  # two on-time lines: better than average, but not 0%
    assert gd == 3 and st[1]["delay"] == 3  # no late history: the overall typical delay
    old = [rec(3, 300, 5)] * 10 + [rec(3, 5, 0)] * 10  # late long ago, on time lately
    st, _, _ = A._stats(old, {}, t)
    assert st[3]["rate"] < 0.5  # recent deliveries count more


# =========================================================================== incident summary

def test_incident_summary_for_leadership(analyst, approver, viewer):
    inc, _, (plants, _, parts) = gasket_outage(analyst)
    s = viewer.get(f"/api/incidents/{inc['id']}/summary").json()
    assert s["headline"] == "Fire at Acme Monterrey press line: 2 parts run short from Fri, Dec 11, $2.2M of sales at risk"
    sec = {x["key"]: x["text"] for x in s["sections"]}
    assert "Acme Monterrey Plant 2 (ACME-MTY) of Acme Seals & Stampings is down; restart expected Tue, Dec 15" in sec["happened"]
    assert "BRK-200 @ PLT-A has no other approved source" in sec["impact"] and "Northway Motors" in sec["impact"]
    assert sec["response"].startswith("No response has been decided yet. Suggested for GSK-100 @ PLT-A:")
    assert sec["needed"] == "Needed: a response for the parts that run short."
    assert s["text"].startswith(s["headline"]) and "Nobody has reviewed it" in s["basis"]

    analyst.post("/api/decisions", json={"incident_id": inc["id"], "part_id": parts["BRK-200"], "plant_id": plants["PLT-A"],
                                         "option": "expedite", "rationale": "air freight from Saltillo", "owner": "ana.buyer",
                                         "due_date": (TODAY + timedelta(days=2)).isoformat(), "allocated_qty": 200,
                                         "estimated_cost": 900})
    sec = {x["key"]: x["text"] for x in viewer.get(f"/api/incidents/{inc['id']}/summary").json()["sections"]}
    assert sec["response"].startswith("1 decision recorded: #") and "$900 (proposed)" in sec["response"]
    assert sec["needed"].startswith("Needed: 1 decision waiting for approval")
    analyst.patch(f"/api/incidents/{inc['id']}", json={"status": "closed"})
    assert viewer.get(f"/api/incidents/{inc['id']}/summary").json()["headline"].endswith(": closed")
    assert viewer.get("/api/incidents/9999/summary").status_code == 404


# =========================================================================== suggested response

def test_suggested_response_ranks_by_coverage_and_cost(analyst, viewer):
    inc, _, (plants, _, parts) = gasket_outage(analyst)
    g = viewer.get(f"/api/incidents/{inc['id']}/suggest").json()
    assert [(p["part_number"], p["plant_code"]) for p in g["pairs"]] == [("GSK-100", "PLT-A"), ("BRK-200", "PLT-A")]
    assert g["do_nothing"]["peak_backlog"] == 1100 and g["rate_per_unit_day"] == 12
    opts = {o["label"]: o for o in g["options"]}
    best = g["options"][0]
    assert best["best"] and best["label"] == "Combined plan: NORTH-AKR, release lot L-2611-07"
    assert best["coverage_pct"] == 41 and best["response_cost"] == 540 and "capacity limited to 300 units" in best["risks"]
    # sorted by total cost (the cost of being short is known), the shortage-moving transfer last
    totals = [o["total_cost"] for o in g["options"] if not o["moves_shortage"]]
    assert totals == sorted(totals)
    moved = opts["transfer from PLT-B"]
    assert moved["moves_shortage"].startswith("PLT-B would then run short") and not moved["best"]
    assert g["options"][-1] is not None and g["options"][-1]["label"] == "transfer from PLT-B"
    assert all(r["type"] != "transfer" for r in best["request"]["responses"])
    assert "Left out of the plan: transfer from PLT-B" in g["text"]

    # saving the suggestion as a scenario gives the same numbers
    sc = analyst.post(f"/api/incidents/{inc['id']}/scenarios",
                      json={"part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], **best["request"]}).json()
    assert sc["results"]["plan"]["peak_backlog"] == best["remaining_peak"]

    # the single-sourced bracket: nothing on record to respond with
    b = viewer.get(f"/api/incidents/{inc['id']}/suggest?part_id={parts['BRK-200']}&plant_id={plants['PLT-A']}").json()
    assert b["options"] == [] and "hold no alternate source" in b["text"]
    assert viewer.get(f"/api/incidents/{inc['id']}/suggest?part_id={parts['VLV-400']}&plant_id={plants['PLT-A']}").status_code == 422
    assert viewer.get(f"/api/incidents/{inc['id']}/suggest?horizon_days=0").status_code == 422
