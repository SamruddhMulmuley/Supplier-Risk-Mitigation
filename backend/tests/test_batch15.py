"""Batch 15: what a supply chain practitioner would pick out. Firm orders versus forecast, shortages that rest
on missing data, margin at risk, trade-compliance screening, sole versus single source, Time-to-Survive and
Time-to-Recover, one date style and real plurals."""
from datetime import date, timedelta

from conftest import TODAY

from app import text as TX


def _import(client_as, entity, rows):
    content = client_as.get(f"/api/imports/templates/{entity}").text + "".join(r + "\n" for r in rows)
    p = client_as.post(f"/api/imports/{entity}/preview", json={"filename": "t.csv", "content": content}).json()
    if p.get("counts", {}).get("error"):
        return p
    r = client_as.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert r.status_code == 200, r.text
    return r.json()


def _preview(client_as, entity, rows):
    content = client_as.get(f"/api/imports/templates/{entity}").text + "".join(r + "\n" for r in rows)
    return client_as.post(f"/api/imports/{entity}/preview", json={"filename": "t.csv", "content": content}).json()


def _shortage(client_as, part, plant):
    items = client_as.get("/api/exceptions").json()["exceptions"]
    return next(x for x in items if x["type"] == "projected_shortage" and x["part_number"] == part
                and x["plant_code"] == plant)


# --------------------------------------------------------------------------- wording

def test_one_date_style_and_real_plurals():
    assert TX.day(date(2026, 12, 8)) == "Tue, Dec 8" and TX.day("2026-12-25") == "Fri, Dec 25" and TX.day(None) == "unknown"
    assert TX.plural(1, "part") == "1 part" and TX.plural(4, "part") == "4 parts" and TX.plural(0, "row") == "0 rows"
    assert TX.plural(2, "part/plant combination") == "2 part/plant combinations" and TX.plural(1200, "unit") == "1,200 units"
    assert TX.verb(1, "runs", "run") == "runs" and TX.verb(3, "runs", "run") == "run"


def test_queue_titles_use_the_ui_date_style(analyst):
    po = _shortage(analyst, "HSE-500", "PLT-B")
    assert po["title"].startswith("Projected shortage on Wed, Dec 9")
    moved = next(x for x in analyst.get("/api/exceptions").json()["exceptions"] if x["type"] == "po_pushed_out")
    assert moved["title"] == "PO PO-7710/1 commitment moved Mon, Dec 7 → Fri, Dec 11"


# --------------------------------------------------------------------------- firm vs forecast

def test_a_shortage_only_against_forecast_is_less_urgent(analyst):
    # VLV-400 @ PLT-A runs short on Dec 25. Make everything after two weeks forecast, with firm orders of 40 a day.
    rows = []
    for i in range(42):
        d = TODAY + timedelta(days=i)
        rows.append(f"VLV-400,PLT-A,{d.isoformat()},100,{100 if i < 14 else 40}")
    _import(analyst, "demand", rows)
    analyst.post("/api/exceptions/refresh")
    x = _shortage(analyst, "VLV-400", "PLT-A")
    assert x["forecast_only"] is True and x["firm_shortage_date"] is None
    assert x["severity"] == "medium"  # an A part, but no firm customer order is short
    assert x["title"] == "Projected shortage on Fri, Dec 25 against forecast only"
    assert "firm customer orders are covered" in x["what_changed"]
    lead = analyst.get("/api/leadership/dashboard").json()
    assert lead["figures"]["parts_short_forecast_only"] == 1
    assert next(r for r in lead["top_risks"] if r["part_number"] == "VLV-400")["forecast_only"] is True
    # the assistant says so too
    a = analyst.post("/api/assist/ask", json={"question": "what runs short in the next 4 weeks at Dayton?"}).json()
    vlv = next(r for r in a["rows"] if r["part_number"] == "VLV-400")
    assert vlv["forecast_only"] is True and vlv["why"][0].startswith("Short only against forecast")


def test_firm_orders_short_too_keeps_the_severity_and_says_when(analyst):
    # the seeded PLT-B gaskets are firm for two weeks and the shortage falls inside them
    x = _shortage(analyst, "GSK-100", "PLT-B")
    assert x["forecast_only"] is False and x["severity"] == "high"
    assert x["firm_shortage_date"] == x["shortage_date_now"] and "firm orders short from" in x["what_changed"]


def test_firm_qty_is_checked_on_import(analyst):
    p = _preview(analyst, "demand", [f"VLV-400,PLT-A,{TODAY.isoformat()},100,120",
                                     f"VLV-400,PLT-A,{(TODAY + timedelta(days=1)).isoformat()},100,-5"])
    errs = [e for r in p["rows"] for e in r["errors"]]
    assert any(e.startswith("firm_qty: is more than qty") for e in errs) and "firm_qty: cannot be negative" in errs
    # a blank split means all firm: the cautious reading
    _import(analyst, "demand", [f"GSK-100,PLT-B,{(TODAY + timedelta(days=20)).isoformat()},60,"])
    assert _shortage(analyst, "GSK-100", "PLT-B")["forecast_only"] is False


# --------------------------------------------------------------------------- data gaps

def test_a_shortage_with_no_stock_count_is_a_data_gap(analyst):
    x = _shortage(analyst, "CLP-600", "PLT-B")
    assert x["data_gap"] == "no stock count on record"
    assert x["title"].startswith("Possible shortage on Mon, Dec 7: no stock count on record")
    assert x["what_changed"].startswith("Stock is unknown and counted as zero")
    # once the stock is counted it is an ordinary shortage again, and counts in the headline figures
    before = analyst.get("/api/leadership/dashboard").json()["figures"]
    _import(analyst, "inventory", [f"CLP-600,PLT-B,{TODAY.isoformat()},300,0"])
    analyst.post("/api/exceptions/refresh")
    x = _shortage(analyst, "CLP-600", "PLT-B")
    assert x["data_gap"] is None and x["title"].startswith("Projected shortage on")
    after = analyst.get("/api/leadership/dashboard").json()
    assert after["figures"]["data_gaps"] == 0 and after["data_gaps"] == []
    assert after["figures"]["parts_short"] == before["parts_short"] + 1
    assert after["figures"]["revenue_at_risk"] > before["revenue_at_risk"]


# --------------------------------------------------------------------------- margin

def test_margin_at_risk_uses_each_products_margin(analyst, viewer):
    d = viewer.get("/api/leadership/dashboard").json()
    m = d["figures"]["margin_at_risk"]
    assert 0 < m < d["figures"]["revenue_at_risk"] and d["figures"]["margin_unknown"] is False
    # a product with no margin on record makes it a lower bound
    _import(analyst, "products", ["ENG-V6,V6 engine assembly,Northway Motors,PLT-A,50,3200,"])
    assert viewer.get("/api/leadership/dashboard").json()["figures"]["margin_at_risk"] == m  # blank keeps the margin
    p = _preview(analyst, "products", ["ENG-V6,V6 engine assembly,Northway Motors,PLT-A,50,3200,140"])
    assert "margin_pct: must be between -100 and 100" in p["rows"][0]["errors"]


# --------------------------------------------------------------------------- compliance

def test_compliance_screening_states_and_actions(analyst):
    sups = {s["code"]: s for s in analyst.get("/api/suppliers").json()}
    assert sups["ACME"]["compliance"]["state"] == "clear" and sups["ACME"]["compliance"]["usable"] is True
    assert sups["FLEX"]["compliance"]["state"] == "overdue"      # screened 400 days ago
    assert sups["SENSX"]["compliance"]["state"] == "review" and "forced-labour" in sups["SENSX"]["compliance"]["notes"]
    acts = analyst.get("/api/actions?status=open&limit=200").json()["items"]
    mine = {a["title"] for a in acts if a["source"] == "compliance"}
    assert any(t.startswith("Compliance: re-screen Flexline Hose") for t in mine)
    assert any(t.startswith("Compliance: resolve the screening question on Sensorix") for t in mine)
    # a screening status needs a date
    p = _preview(analyst, "suppliers", ["NEWCO,New Co,US,,clear,,"])
    assert "compliance_screened_on: required when compliance_status is given" in p["rows"][0]["errors"]


def test_a_blocked_supplier_is_not_a_usable_backup(analyst):
    _import(analyst, "suppliers", [f"NORTH,Northline Gaskets,US,ana.buyer,blocked,{TODAY.isoformat()},Denied-party list match"])
    analyst.post("/api/exceptions/refresh")
    sp = {(r["part_number"], r["plant_code"]): r for r in analyst.get("/api/chain/single-points").json()["items"]}
    gsk = sp[("GSK-100", "PLT-A")]
    keys = {f["key"] for f in gsk["flags"]}
    assert "compliance_blocked" in keys and "single_source" in keys  # Northline no longer counts as a backup
    br = analyst.get(f"/api/backup-readiness?part_id={gsk['part_id']}&plant_id={gsk['plant_id']}").json()
    north = next(b for b in br["backups"] if b["site_code"] == "NORTH-AKR")
    assert north["compliance_blocked"] is True and "blocked by compliance screening" in north["what_would_close_gap"][0]
    acts = analyst.get("/api/actions?status=open&limit=200").json()["items"]
    assert any(a["title"].startswith("Compliance: Northline Gaskets is blocked") for a in acts)
    # clearing it closes that action
    _import(analyst, "suppliers", [f"NORTH,Northline Gaskets,US,ana.buyer,clear,{TODAY.isoformat()},"])
    analyst.post("/api/exceptions/refresh")
    acts = analyst.get("/api/actions?status=open&limit=200").json()["items"]
    assert not any(a["title"].startswith("Compliance: Northline Gaskets is blocked") for a in acts)


def test_a_reimport_without_screening_columns_keeps_the_screening(analyst):
    _import(analyst, "suppliers", ["SENSX,Sensorix,MY,quinn.sqe,,,"])
    s = next(s for s in analyst.get("/api/suppliers").json() if s["code"] == "SENSX")
    assert s["compliance"]["state"] == "review"


# --------------------------------------------------------------------------- sole vs single source

def test_sole_source_is_told_apart_from_single_source(analyst):
    sp = {(r["part_number"], r["plant_code"]): r for r in analyst.get("/api/chain/single-points").json()["items"]}
    hose, brk = sp[("HSE-500", "PLT-B")], sp[("BRK-200", "PLT-A")]
    assert hose["sole_source"] is True and [f["key"] for f in hose["flags"]][0] == "sole_source"
    assert hose["mitigation"].startswith("Sole source: a second supplier is not an option")
    assert brk["sole_source"] is False and brk["flags"][0]["key"] == "single_source"
    assert brk["mitigation"].startswith("Single source by choice: qualify a second supplier")
    # dual sourcing does not suggest a second supplier for a part only one company can make
    dual = analyst.get("/api/planning/dual-sourcing").json()
    assert not any(r["part_number"] == "HSE-500" for r in dual["items"])


# --------------------------------------------------------------------------- TTS / TTR

def test_time_to_survive_and_time_to_recover(analyst):
    rows = analyst.get("/api/backup-readiness/critical").json()
    vlv = next(r for r in rows if r["part_number"] == "VLV-400" and r["site_code"] == "FLOW-IND")
    # TTS = days the plant runs on stock if the primary stops today; TTR = days until the backup's first usable receipt
    assert vlv["time_to_survive_days"] == vlv["first_uncovered_day"] - 1
    assert vlv["time_to_recover_days"] == vlv["earliest_backup_usable_day"] - 1
    assert vlv["uncovered_days"] == max(vlv["time_to_recover_days"] - vlv["time_to_survive_days"], 0)
