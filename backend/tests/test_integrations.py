"""Batch 12: Excel uploads, ERP connections (database and folder), scheduled imports, the read-only
API with keys. Seeded "today" is 2026-12-05 (see conftest)."""
import base64
import io
import os
import sqlite3
import time as _time
import zipfile
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import db as dbmod, integrations as IG, xlsx, xlsx_read
from app.models import (ApiKey, AuditLog, ConnectionRun, DataConnection, ExceptionItem, ExceptionRun, ImportBatch,
                        InventorySnapshot, POLine)
from conftest import TODAY, as_user


@pytest.fixture(autouse=True)
def _clean_rate():
    IG._calls.clear()
    yield
    IG._calls.clear()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


# =========================================================================== Excel upload

def test_excel_upload_previews_like_a_csv(analyst):
    rows = [["GSK-100", "PLT-A", TODAY, 600, 150], ["BRK-200", "PLT-A", TODAY, 300, 0]]
    data = xlsx.workbook([
        {"name": "Notes", "columns": ["read me"], "rows": [["the inventory sheet is next"]]},
        {"name": "inventory", "columns": ["part_number", "plant_code", {"name": "as_of", "type": "date"},
                                          {"name": "usable_qty", "type": "number"},
                                          {"name": "quarantined_qty", "type": "number"}], "rows": rows}])
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "stock.xlsx", "content_base64": _b64(data)})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["sheet"] == "inventory"  # the sheet named like the import, not the first one
    assert p["counts"] == {"unchanged": 1, "update": 1}
    upd = next(x for x in p["rows"] if x["action"] == "update")
    assert upd["changes"]["usable_qty"] == [320.0, 300.0]
    with dbmod.SessionLocal() as db:
        b = db.get(ImportBatch, p["batch_id"])
        assert b.filename == "stock.xlsx" and b.content.startswith("part_number,plant_code,as_of,usable_qty")
        assert "2026-12-05" in b.content  # the date cell came through as a date
    c = analyst.post(f"/api/imports/batches/{p['batch_id']}/commit")
    assert c.status_code == 200 and c.json()["applied"]["update"] == 1


def _hand_made_xlsx(sheet_xml: str, shared: list[str], extra: dict | None = None) -> bytes:
    """A workbook written the way Excel writes it: shared strings, styles with date/time formats."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="rId1" Type="worksheet" Target="/xl/worksheets/s.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
        z.writestr("xl/styles.xml", '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   '<numFmts count="1"><numFmt numFmtId="170" formatCode="dd/mm/yyyy"/></numFmts>'
                   '<cellXfs count="4"><xf numFmtId="0"/><xf numFmtId="170"/><xf numFmtId="20"/><xf numFmtId="4"/></cellXfs>'
                   '</styleSheet>')
        extra = extra or {}
        z.writestr("xl/worksheets/s.xml", extra.get("xl/worksheets/s.xml") or
                   '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                   f"<sheetData>{sheet_xml}</sheetData></worksheet>")
    return buf.getvalue()


def test_excel_reader_handles_shared_strings_dates_times_booleans_formulas():
    sheet = ('<row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2" t="s"><v>1</v></c><c r="D2" t="s"><v>2</v></c></row>'
             '<row r="3"><c r="A3" t="s"><v>3</v></c><c r="B3" s="1"><v>46361</v></c><c r="C3" s="2"><v>0.5625</v></c>'
             '<c r="D3" t="b"><v>1</v></c><c r="E3" s="3"><f>2*2</f><v>4.0999999999999996</v></c></row>'
             '<row r="5"/>')
    csv_text, name = xlsx_read.to_csv(_hand_made_xlsx(sheet, ["ref", "when", "flag", "PO-1"]))
    assert name == "Sheet1"
    # the empty first row and trailing empty row are dropped; the gap in column C stays a gap
    assert csv_text.splitlines() == ["ref,when,,flag", "PO-1,2026-12-05,13:30,true,4.1"]


def test_excel_upload_refusals(analyst, monkeypatch):
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": _b64(b"not a zip")})
    assert r.status_code == 422 and "not an Excel .xlsx file" in r.json()["detail"]
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": "%%%"})
    assert r.status_code == 422 and "bad encoding" in r.json()["detail"]
    evil = _hand_made_xlsx("", [], {"xl/worksheets/s.xml": "<!DOCTYPE x [<!ENTITY a 'aaaa'>]><worksheet/>"})
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": _b64(evil)})
    assert r.status_code == 422 and "DOCTYPE or ENTITY" in r.json()["detail"]
    damaged = _hand_made_xlsx('<row r="1"><c r="A1" t="inlineStr"><is><t>part_number</t></is></c></row>', [])
    damaged = damaged.replace(b"part_number", b"PART_NUMBER")  # contents no longer match their checksum
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": _b64(damaged)})
    assert r.status_code == 422 and "damaged" in r.json()["detail"]
    monkeypatch.setattr(xlsx_read, "MAX_UNCOMPRESSED", 1000)
    big = _hand_made_xlsx('<row r="1"><c r="A1" t="inlineStr"><is><t>' + "x" * 5000 + "</t></is></c></row>", [])
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": _b64(big)})
    assert r.status_code == 422 and "too large once unpacked" in r.json()["detail"]
    monkeypatch.setenv("MAX_UPLOAD_MB", "0.001")
    r = analyst.post("/api/imports/inventory/preview", json={"filename": "x.xlsx", "content_base64": _b64(big)})
    assert r.status_code == 413


# =========================================================================== connection settings

@pytest.mark.parametrize("kind,cfg,sched,msg", [
    ("folder", {"folder": "../etc", "pattern": "*.csv"}, None, "inside the import folder"),
    ("folder", {"folder": "/etc", "pattern": "*.csv"}, None, "inside the import folder"),
    ("folder", {"folder": "erp", "pattern": "a/b.csv"}, None, "File pattern"),
    ("folder", {"folder": "erp", "pattern": "*.exe"}, None, "File pattern"),
    ("database", {"url_env": "DATABASE_URL", "query": "select 1"}, None, "ERP_<NAME>"),
    ("database", {"url_env": "ERP_X", "query": "delete from po"}, None, "Only a SELECT"),
    ("database", {"url_env": "ERP_X", "query": "select 1; drop table po"}, None, "Only one statement"),
    ("database", {"url_env": "ERP_X", "query": "with x as (delete from po returning *) select * from x"}, None, "only read"),
    ("database", {"url_env": "ERP_X", "query": "select * into copy_po from po"}, None, "only read"),
    ("database", {"url_env": "ERP_X", "query": "select 1"}, "25:00", "24-hour"),
])
def test_connection_settings_are_checked(kind, cfg, sched, msg):
    with pytest.raises(ValueError, match=msg.replace("<", ".").replace(">", ".")):
        IG.check_config(kind, "po_lines", cfg, sched, "skip_rows")


def test_a_query_may_mention_columns_named_like_keywords():
    IG.check_query("select created_at, update_flag, 'delete me' as note from po;")


# =========================================================================== database connection

@pytest.fixture()
def erp(tmp_path, monkeypatch):
    """A SQLite 'ERP' holding the seeded open PO lines in SAP-style columns."""
    path = tmp_path / "erp.sqlite"
    with dbmod.SessionLocal() as db:
        pos = db.scalars(select(POLine).order_by(POLine.id)).all()
        con = sqlite3.connect(path)
        con.execute("create table EKPO (EBELN, EBELP, MATNR, WERKS, SITE, MENGE, MEINS, BEDAT, EINDT, UZEIT, CONF, "
                    "TRANSIT, STATUS, EKGRP)")
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        for p in pos:
            con.execute("insert into EKPO values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                p.po_number, p.line_number, p.part.part_number, p.plant.code, p.site.code, p.qty, p.uom,
                iso(p.order_date), iso(p.commit_date), p.arrival_time.strftime("%H:%M") if p.arrival_time else None,
                p.confirmed, p.in_transit, p.status, p.buyer))
        con.commit()
        con.close()
    monkeypatch.setenv("ERP_TEST_URL", f"sqlite:///{path}")
    return path


QUERY = ("select EBELN as po_number, EBELP as line_number, MATNR as part_number, WERKS as plant_code, "
         "SITE as site_code, MENGE as qty, MEINS as uom, BEDAT as order_date, EINDT as commit_date, "
         "UZEIT as arrival_time, CONF as confirmed, TRANSIT as in_transit, STATUS as status, EKGRP as buyer from EKPO")


def _create(approver, **kw):
    body = {"name": "SAP POs", "entity": "po_lines", "kind": "database",
            "config": {"url_env": "ERP_TEST_URL", "query": QUERY}, "schedule_time": "02:00", **kw}
    r = approver.post("/api/integrations/connections", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_database_connection_imports_through_the_importer(approver, analyst, viewer, erp):
    assert viewer.post("/api/integrations/connections", json={}).status_code in (403, 422)
    c = _create(approver)
    assert c["env_set"] is True and c["next_run"].endswith("02:00")
    ov = viewer.get("/api/integrations").json()
    assert "ERP_TEST_URL" in ov["env_names"] and ov["can_manage"] is False and ov["can_run"] is False
    t = approver.post(f"/api/integrations/connections/{c['id']}/test").json()
    assert t["ok"] is True and t["header_errors"] == [] and t["counts"] == {"unchanged": t["rows"]}
    # the ERP moves one delivery: the next run picks it up and the queue sees the push-out
    con = sqlite3.connect(erp)
    con.execute("update EKPO set EINDT = '2026-12-20' where EBELN = 'PO-4470' and EBELP = 1")
    con.commit()
    con.close()
    assert viewer.post(f"/api/integrations/connections/{c['id']}/run").status_code == 403
    r = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()
    assert r["run"]["status"] == "ok" and r["run"]["counts"]["update"] == 1 and r["run"]["source"] == "query"
    assert r["run"]["message"].startswith("0 new, 1 changed,")
    with dbmod.SessionLocal() as db:
        po = db.scalars(select(POLine).where(POLine.po_number == "PO-4470")).one()
        assert po.commit_date.isoformat() == "2026-12-20" and po.previous_commit_date is not None
        assert db.scalars(select(ExceptionItem).where(ExceptionItem.type == "po_pushed_out",
                                                      ExceptionItem.key.contains(f"po_line:{po.id}:"))).first()
        b = db.get(ImportBatch, r["run"]["batch_id"])
        assert b.status == "committed" and b.created_by == f"connection:{c['id']}"
        assert db.scalars(select(AuditLog).where(AuditLog.action == "connection.run")).one().username == "ana.buyer"
    # nothing new in the ERP: recorded, nothing imported
    r2 = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()["run"]
    assert r2["status"] == "no_change" and r2["batch_id"] is None
    runs = viewer.get(f"/api/integrations/connections/{c['id']}/runs").json()
    assert [x["status"] for x in runs] == ["no_change", "ok"]


def test_database_connection_failures_are_recorded(approver, analyst, erp, monkeypatch):
    c = _create(approver, config={"url_env": "ERP_TEST_URL", "query": "select * from NO_SUCH_TABLE"})
    r = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()["run"]
    assert r["status"] == "failed" and r["message"].startswith("The database refused the query: no such table")
    monkeypatch.delenv("ERP_TEST_URL")
    r = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()["run"]
    assert r["status"] == "failed" and "no ERP_TEST_URL environment variable" in r["message"]
    monkeypatch.setenv("ERP_TEST_URL", "nosuchdriver://x")
    r = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()["run"]
    assert r["status"] == "failed" and r["message"].startswith("Cannot use the address in ERP_TEST_URL")
    monkeypatch.setenv("MAX_IMPORT_ROWS", "3")
    monkeypatch.setenv("ERP_TEST_URL", f"sqlite:///{erp}")
    p = approver.patch(f"/api/integrations/connections/{c['id']}", json={"config": {"url_env": "ERP_TEST_URL", "query": QUERY}})
    assert p.status_code == 200
    r = analyst.post(f"/api/integrations/connections/{c['id']}/run").json()["run"]
    assert r["status"] == "failed" and "more than 3 rows" in r["message"]
    # the stored settings never hold the address, only the variable's name
    with dbmod.SessionLocal() as db:
        assert "sqlite" not in str(db.get(DataConnection, c["id"]).config)


def test_a_writing_query_is_refused_and_nothing_is_kept(approver, erp):
    r = approver.post("/api/integrations/connections", json={
        "name": "Bad", "entity": "po_lines", "kind": "database",
        "config": {"url_env": "ERP_TEST_URL", "query": "update EKPO set MENGE = 0"}})
    assert r.status_code == 422 and "Only a SELECT" in r.json()["detail"]


# =========================================================================== folder connection

def _csv(rows):
    return "part_number,plant_code,as_of,usable_qty\n" + "".join(f"{a},{b},{c},{d}\n" for a, b, c, d in rows)


def test_folder_connection_reads_the_newest_file_and_follows_the_error_rule(approver, analyst, tmp_path, monkeypatch):
    monkeypatch.setenv("IMPORT_ROOT", str(tmp_path))
    folder = tmp_path / "erp" / "stock"
    folder.mkdir(parents=True)
    (folder / "stock_1.csv").write_text(_csv([("GSK-100", "PLT-A", "2026-12-05", 1)]))
    os.utime(folder / "stock_1.csv", (_time.time() - 100, _time.time() - 100))
    (folder / "stock_2.csv").write_text(_csv([("GSK-100", "PLT-A", "2026-12-05", 610), ("NOPE-1", "PLT-A", "2026-12-05", 5)]))
    (folder / "other.csv").write_text("ignored")
    r = approver.post("/api/integrations/connections", json={
        "name": "Stock drop", "entity": "inventory", "kind": "folder", "on_errors": "stop",
        "config": {"folder": "erp/stock", "pattern": "stock_*.csv"}})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    run = analyst.post(f"/api/integrations/connections/{cid}/run").json()["run"]
    assert run["status"] == "stopped" and run["source"] == "stock_2.csv"
    assert "1 row has errors, so nothing was imported" in run["message"]
    with dbmod.SessionLocal() as db:
        assert db.get(ImportBatch, run["batch_id"]).status == "previewed"
        inv = db.scalars(select(InventorySnapshot).where(InventorySnapshot.as_of == TODAY,
                                                         InventorySnapshot.usable_qty == 610)).first()
        assert inv is None
    # skip bad rows instead: the good row goes in
    assert approver.patch(f"/api/integrations/connections/{cid}", json={"on_errors": "skip_rows"}).status_code == 200
    run = analyst.post(f"/api/integrations/connections/{cid}/run").json()["run"]
    assert run["status"] == "partial" and run["counts"]["update"] == 1 and run["counts"]["error"] == 1
    # an Excel file in the folder works too
    (folder / "stock_3.xlsx").write_bytes(xlsx.workbook([{"name": "inventory",
        "columns": ["part_number", "plant_code", {"name": "as_of", "type": "date"}, {"name": "usable_qty", "type": "number"}],
        "rows": [["GSK-100", "PLT-A", TODAY, 620]]}]))
    approver.patch(f"/api/integrations/connections/{cid}", json={"config": {"folder": "erp/stock", "pattern": "stock_*"}})
    run = analyst.post(f"/api/integrations/connections/{cid}/run").json()["run"]
    assert run["status"] == "ok" and run["source"] == "stock_3.xlsx" and run["counts"]["update"] == 1
    # an empty folder is a failed run with a reason
    approver.patch(f"/api/integrations/connections/{cid}", json={"config": {"folder": "erp/stock", "pattern": "none_*.csv"}})
    run = analyst.post(f"/api/integrations/connections/{cid}/run").json()["run"]
    assert run["status"] == "failed" and run["message"] == "No file matching none_*.csv in erp/stock."


def test_folder_must_stay_inside_the_import_root(approver, tmp_path, monkeypatch):
    root = tmp_path / "inbox"
    root.mkdir()
    (tmp_path / "secret").mkdir()
    (root / "link").symlink_to(tmp_path / "secret")
    monkeypatch.setenv("IMPORT_ROOT", str(root))
    r = approver.post("/api/integrations/connections", json={
        "name": "Escape", "entity": "inventory", "kind": "folder", "config": {"folder": "link", "pattern": "*.csv"}})
    assert r.status_code == 422 and "inside the import folder" in r.json()["detail"]


# =========================================================================== schedule

def test_scheduled_runs_happen_once_a_day_and_refresh_the_queue(approver, erp):
    c = _create(approver, schedule_time="02:00")
    off = _create(approver, name="Disabled", enabled=False)
    with dbmod.SessionLocal() as db:
        assert IG.run_due(db, datetime(2026, 12, 5, 1, 59)) == []
        # the scheduler was not running at 02:00: today's run is shown as waiting, then happens at the next check
        assert IG.connection_out(db, db.get(DataConnection, c["id"]), datetime(2026, 12, 5, 9, 0))["todays_run_waiting"]
        runs = IG.run_due(db, datetime(2026, 12, 5, 2, 0))
        assert [(r.connection_id, r.trigger, r.scheduled_for) for r in runs] == [(c["id"], "schedule", TODAY)]
        assert runs[0].status == "ok"
        assert db.scalars(select(ExceptionRun).order_by(ExceptionRun.id.desc())).first().trigger == "scheduled_import"
        assert IG.run_due(db, datetime(2026, 12, 5, 23, 0)) == []  # already ran for today
        assert not IG.connection_out(db, db.get(DataConnection, c["id"]), datetime(2026, 12, 5, 9, 0))["todays_run_waiting"]
        # a second scheduler racing for the same slot gets nothing
        conn = db.get(DataConnection, c["id"])
        assert IG.run_connection(db, conn, "schedule", "scheduler", scheduled_for=TODAY) is None
        assert db.scalars(select(ConnectionRun).where(ConnectionRun.connection_id == off["id"])).first() is None
        assert IG.next_run(conn, datetime(2026, 12, 5, 3, 0)) == datetime(2026, 12, 6, 2, 0)


# =========================================================================== read-only API

def _key(approver, name="BI tool", days=365):
    r = approver.post("/api/integrations/api-keys", json={"name": name, "days": days})
    assert r.status_code == 200, r.text
    return r.json()


def test_api_keys_give_read_only_access_to_v1(approver, analyst, client):
    assert analyst.post("/api/integrations/api-keys", json={"name": "Mine"}).status_code == 403
    k = _key(approver)
    token = k["key"]
    assert token.startswith("srk_") and k["prefix"] == token[:10] and k["status"] == "active"
    listed = approver.get("/api/integrations/api-keys").json()
    assert "key" not in listed[0] and listed[0]["prefix"] == k["prefix"]
    with dbmod.SessionLocal() as db:
        assert token not in str(db.get(ApiKey, k["id"]).key_hash)
    h = {"Authorization": f"Bearer {token}"}
    s = client.get("/api/v1/summary", headers=h).json()
    assert s["as_of"] == "2026-12-05" and s["parts_short"] == 4 and s["revenue_at_risk"] == 2_241_360.0 and s["data_gaps"] == 1
    sh = client.get("/api/v1/shortages", headers={"X-API-Key": token}).json()
    assert sh["horizon_days"] == 28 and sh["items"][0]["part_number"] == "VLV-400"
    # a shortage that rests on missing data is still listed, last, and says so
    assert sh["items"][-1]["part_number"] == "CLP-600" and sh["items"][-1]["data_gap"] == "no stock count on record"
    assert all(i["plant_code"] == "PLT-A" for i in client.get("/api/v1/shortages?plant=PLT-A", headers=h).json()["items"])
    ex = client.get("/api/v1/exceptions?limit=3", headers=h).json()
    assert len(ex["items"]) == 3 and ex["next_offset"] == 3 and ex["total"] > 3
    keys = [x["key_date"] for x in ex["items"]]
    assert keys == sorted(keys)
    hi = client.get("/api/v1/exceptions?severity=high&limit=500", headers=h).json()
    assert {i["severity"] for i in hi["items"]} == {"high"} and hi["next_offset"] is None
    assert client.get("/api/v1/exceptions?status=bogus", headers=h).status_code == 422
    sup = {x["code"]: x for x in client.get("/api/v1/suppliers", headers=h).json()["items"]}
    assert sup["SENSX"]["risk"] == "critical" and "SENS-PEN" in sup["SENSX"]["sites"]
    assert sup["OMNI"]["status"] == "restricted"
    with dbmod.SessionLocal() as db:
        assert db.get(ApiKey, k["id"]).use_count == 7
    assert approver.get("/api/integrations/api-keys").json()[0]["last_used_at"] is not None


def test_bad_keys_and_other_identities_are_refused(approver, client):
    k = _key(approver)
    old = _key(approver, "Old", days=1)
    gone = _key(approver, "Gone")
    assert approver.post(f"/api/integrations/api-keys/{gone['id']}/revoke").json()["status"] == "revoked"
    with dbmod.SessionLocal() as db:
        db.get(ApiKey, old["id"]).expires_on = TODAY - timedelta(days=1)
        db.commit()
    answers = [client.get("/api/v1/summary", headers=h) for h in (
        {"Authorization": f"Bearer {gone['key']}"}, {"Authorization": f"Bearer {old['key']}"},
        {"Authorization": "Bearer srk_unknown"}, {"X-Demo-User": "pat.approver"}, {})]
    assert {r.status_code for r in answers} == {401} and len({r.text for r in answers}) == 1
    # a key opens nothing outside /api/v1
    assert client.get("/api/suppliers", headers={"Authorization": f"Bearer {k['key']}"}).status_code == 401
    with dbmod.SessionLocal() as db:
        acts = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "api_key"))]
        assert acts.count("api_key.create") == 3 and acts.count("api_key.revoke") == 1


def test_api_rate_limit(approver, client, monkeypatch):
    monkeypatch.setattr(IG, "RATE_PER_MINUTE", 3)
    h = {"X-API-Key": _key(approver)["key"]}
    codes = [client.get("/api/v1/suppliers", headers=h).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert IG.rate_ok(999, now=0) and IG.rate_ok(999, now=1) and IG.rate_ok(999, now=2)
    assert not IG.rate_ok(999, now=30) and IG.rate_ok(999, now=61)
