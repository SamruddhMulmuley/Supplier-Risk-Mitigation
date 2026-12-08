"""Batch 2: the worked exceptions queue, demand history, daily snapshots, morning digest."""
from datetime import date, timedelta

from conftest import TODAY

def _po_csv(analyst, rows: list[str]) -> str:
    return analyst.get("/api/imports/templates/po_lines").text + "".join(r + "\n" for r in rows)


def _import(analyst, entity, content):
    p = analyst.post(f"/api/imports/{entity}/preview", json={"filename": "t.csv", "content": content}).json()
    r = analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert r.status_code == 200, r.text
    return r.json()


def _find(client_as, pred, status="all"):
    items = client_as.get(f"/api/exceptions?status={status}").json()["exceptions"]
    return [e for e in items if pred(e)]


def _one(client_as, pred, status="all"):
    hits = _find(client_as, pred, status)
    assert len(hits) == 1, [h["id"] for h in hits]
    return hits[0]


def test_seeded_queue_has_history_and_workflow(analyst):
    data = analyst.get("/api/exceptions").json()
    assert data["last_refresh"]["trigger"] == "seed"
    assert data["counts"]["active"] == len(data["exceptions"]) > 0
    assert data["counts"]["snoozed"] == 1
    new = [e for e in data["exceptions"] if e["is_new"]]
    assert {e["type"] for e in new} >= {"po_pushed_out", "demand_increase"}  # arrived with this morning's files
    ack = [e for e in data["exceptions"] if e["status"] == "acknowledged"]
    assert len(ack) == 1 and ack[0]["type"] == "po_late" and ack[0]["comments"] == 1
    hist = analyst.get("/api/exceptions/history?days=3").json()
    assert [d["date"] for d in hist] == [(TODAY - timedelta(days=1)).isoformat(), TODAY.isoformat()]


def test_acknowledge_and_permissions(analyst, viewer):
    e = _find(analyst, lambda e: e["status"] == "open" and e["severity"] == "high", "active")[0]
    assert viewer.post(f"/api/exceptions/{e['item_id']}/acknowledge", json={}).status_code == 403
    r = analyst.post(f"/api/exceptions/{e['item_id']}/acknowledge", json={"note": "on it"})
    assert r.status_code == 200 and r.json()["status"] == "acknowledged" and r.json()["acknowledged_by"] == "ana.buyer"
    assert r.json()["sla_breached"] is False
    assert analyst.post(f"/api/exceptions/{e['item_id']}/acknowledge", json={}).status_code == 409
    assert [ev["kind"] for ev in r.json()["events"]][-1] == "acknowledged"
    assert any(a["action"] == "exception_acknowledge" for a in analyst.get("/api/audit?limit=200").json()["items"])


def test_snooze_rules_and_wake_up(analyst, monkeypatch):
    e = _find(analyst, lambda e: e["status"] == "open" and e["type"] == "sourcing_missing", "active")[0]
    url = f"/api/exceptions/{e['item_id']}/snooze"
    assert analyst.post(url, json={"until": (TODAY + timedelta(days=2)).isoformat()}).status_code == 400  # no reason
    assert analyst.post(url, json={"note": "x", "until": TODAY.isoformat()}).status_code == 400
    assert analyst.post(url, json={"note": "x", "until": (TODAY + timedelta(days=31)).isoformat()}).status_code == 400
    r = analyst.post(url, json={"note": "supplier on holiday", "until": (TODAY + timedelta(days=2)).isoformat()})
    assert r.json()["status"] == "snoozed"
    assert e["item_id"] not in [x["item_id"] for x in analyst.get("/api/exceptions").json()["exceptions"]]
    # two days later the first request of the day recalculates the queue and the snooze ends
    monkeypatch.setenv("DEMO_TODAY", (TODAY + timedelta(days=2)).isoformat())
    assert analyst.get(f"/api/exceptions/{e['item_id']}").json()["status"] == "snoozed"  # detail does not recalc
    assert e["item_id"] in [x["item_id"] for x in analyst.get("/api/exceptions").json()["exceptions"]]
    back = analyst.get(f"/api/exceptions/{e['item_id']}").json()
    assert back["status"] == "open" and back["events"][-1]["kind"] == "snooze_ended"
    assert analyst.get("/api/exceptions").json()["last_refresh"]["trigger"] == "new_day"


def test_condition_gone_clears_and_comes_back(analyst):
    row = "PO-9100,1,GSK-100,PLT-A,ACME-MTY,50,EA,,2026-12-10,,{c},no,open,ana.buyer"
    r = _import(analyst, "po_lines", _po_csv(analyst, [row.format(c="no")]))
    assert r["exceptions"]["new"] >= 1
    is_it = lambda e: e["type"] == "po_unconfirmed" and "PO-9100/1" in e["title"]  # noqa: E731
    e = _one(analyst, is_it)
    assert e["status"] == "open" and e["is_new"]
    _import(analyst, "po_lines", _po_csv(analyst, [row.format(c="yes")]))
    e = _one(analyst, is_it)
    assert e["status"] == "cleared" and e["cleared_at"]
    assert analyst.post(f"/api/exceptions/{e['item_id']}/acknowledge", json={}).status_code == 409
    _import(analyst, "po_lines", _po_csv(analyst, [row.format(c="no")]))
    e = _one(analyst, is_it)
    assert e["status"] == "open" and e["occurrences"] == 2
    kinds = [ev["kind"] for ev in analyst.get(f"/api/exceptions/{e['item_id']}").json()["events"]]
    assert kinds == ["created", "cleared", "reappeared"]


def test_resolved_item_reopens_when_it_gets_worse(analyst):
    is_short = lambda e: e["type"] == "projected_shortage" and e["part_number"] == "GSK-100" and e["plant_code"] == "PLT-B"  # noqa
    e = _one(analyst, is_short)
    assert analyst.post(f"/api/exceptions/{e['item_id']}/resolve", json={}).status_code == 400  # note required
    r = analyst.post(f"/api/exceptions/{e['item_id']}/resolve", json={"note": "Buffer build approved"})
    assert r.json()["status"] == "resolved"
    # a refresh that finds nothing worse keeps it resolved
    analyst.post("/api/exceptions/refresh")
    assert _one(analyst, is_short)["status"] == "resolved"
    # demand jumps the day after tomorrow: the shortage date moves earlier, so it reopens
    earlier = (TODAY + timedelta(days=2)).isoformat()
    _import(analyst, "demand", analyst.get("/api/imports/templates/demand").text + f"GSK-100,PLT-B,{earlier},5000\n")
    e = _one(analyst, is_short)
    assert e["status"] == "open" and e["shortage_date_now"] <= earlier
    ev = analyst.get(f"/api/exceptions/{e['item_id']}").json()["events"][-1]
    assert ev["kind"] == "worsened" and ev["by"] == "system" and ev["details"]["was_status"] == "resolved"


def test_assignment_sticks_across_refresh(analyst):
    e = _find(analyst, lambda e: e["status"] == "open" and e["owner"] != "quinn.sqe", "active")[0]
    assert analyst.post(f"/api/exceptions/{e['item_id']}/assign", json={"owner": "nobody"}).status_code == 400
    r = analyst.post(f"/api/exceptions/{e['item_id']}/assign", json={"owner": "quinn.sqe"})
    assert r.json()["owner"] == "quinn.sqe" and r.json()["owner_set_by_user"]
    analyst.post("/api/exceptions/refresh")
    assert analyst.get(f"/api/exceptions/{e['item_id']}").json()["owner"] == "quinn.sqe"


def test_bulk_is_all_or_nothing(analyst):
    items = analyst.get("/api/exceptions").json()["exceptions"]
    opens = [e["item_id"] for e in items if e["status"] == "open"][:3]
    acked = [e["item_id"] for e in items if e["status"] == "acknowledged"][:1]
    r = analyst.post("/api/exceptions-bulk", json={"action": "acknowledge", "item_ids": opens + acked})
    assert r.status_code == 409
    assert all(analyst.get(f"/api/exceptions/{i}").json()["status"] == "open" for i in opens)
    r = analyst.post("/api/exceptions-bulk", json={"action": "snooze", "item_ids": opens, "note": "batch",
                                                   "until": (TODAY + timedelta(days=1)).isoformat()})
    assert r.status_code == 200 and r.json()["changed"] == 3
    assert all(analyst.get(f"/api/exceptions/{i}").json()["status"] == "snoozed" for i in opens)


def test_digest_and_html(analyst, approver):
    d = analyst.get("/api/digest").json()
    assert d["user"]["username"] == "ana.buyer"
    assert d["counts"]["new"] >= 2 and d["counts"]["worsened"] >= 1
    assert all(e["owner"] == "ana.buyer" for e in d["mine"])
    assert approver.get("/api/digest").json()["counts"]["overdue"] >= d["counts"]["overdue"]
    html = analyst.get("/api/digest/preview").text
    assert html.startswith("<!doctype html>") and "Good morning, Ana" in html and "<script" not in html


def test_summary_uses_queue(analyst):
    s = analyst.get("/api/summary").json()
    assert s["counts"]["new"] >= 2 and "sla_breached" in s["counts"]
    assert all(e["status"] in ("open", "acknowledged") for e in s["top_exceptions"])
    assert len(s["since_yesterday"]) == 2


def test_demand_history_is_kept(analyst):
    parts = {p["part_number"]: p for p in analyst.get("/api/parts").json()}
    plants = {p["code"]: p for p in analyst.get("/api/meta").json()["plants"]}
    d = analyst.get(f"/api/parts/{parts['GSK-100']['id']}", params={"plant_id": plants["PLT-B"]["id"]}).json()
    hist = d["demand_history"]
    assert hist and all(h["old_qty"] is not None or h["batch_id"] for h in hist)
    assert sum(h["delta"] for h in hist) == 300  # demand_v2 added 300 units at PLT-B
    assert any(e["type"] == "demand_increase" for e in d["exceptions"])
