"""Batch 11: leadership dashboard, decision outcomes, monthly report (PDF and Excel), Excel export
of any table. Seeded "today" is 2026-12-05 (see conftest)."""
import io
import re
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree as ET

from sqlalchemy import func, select

from app import chain as CH, db as dbmod, leadership as L, pdf, queue, xlsx
from app.models import AuditLog, Decision, ExecSnapshot, InventorySnapshot

from conftest import TODAY

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _db():
    return dbmod.SessionLocal()


# --------------------------------------------------------------------------- dashboard

def test_dashboard_figures_top_risks_and_change(viewer):
    d = viewer.get("/api/leadership/dashboard").json()
    f = d["figures"]
    # CLP-600 @ PLT-B has no stock count, so its shortage may not be real: it is a data gap, not in the totals
    assert f["parts_short"] == 4 and f["parts_short_critical"] == 3
    assert f["revenue_at_risk"] == 2_241_360.0 and f["revenue_unknown"] is False
    assert f["data_gaps"] == 1 and f["revenue_unconfirmed"] == 1_632_000.0
    # margin at risk: each product's revenue at risk x its gross margin
    assert f["margin_at_risk"] == 417_236.8 and f["margin_unknown"] is False
    assert f["suppliers_high_risk"] == 2 and f["actions_overdue"] == 2
    gap = d["data_gaps"][0]
    assert (gap["part_number"], gap["plant_code"], gap["shortage_date"]) == ("CLP-600", "PLT-B", "2026-12-07")
    assert gap["data_gap"] == "no stock count on record" and gap["customers"] == ["Northway Motors", "Coastal Marine"]
    assert all(not r["data_gap"] for r in d["top_risks"])
    top = d["top_risks"][0]
    assert (top["part_number"], top["plant_code"]) == ("VLV-400", "PLT-A") and top["revenue_at_risk"] == 1_460_000.0
    # sorted by revenue, highest first
    revs = [r["revenue_at_risk"] for r in d["top_risks"]]
    assert revs == sorted(revs, reverse=True)
    # the open buffer-build decision shows as the plan for GSK-100 at PLT-B
    gsk = next(r for r in d["top_risks"] if r["part_number"] == "GSK-100" and r["plant_code"] == "PLT-B")
    assert gsk["plan"]["status"] == "approved" and gsk["suppliers"] == ["Sealtec Industrial"]
    # change against the latest figures at least 30 days old (sample history, 2026-10-31)
    assert d["compared_with"] == "2026-10-31"
    c = d["changes"]["revenue_at_risk"]
    assert c["direction"] == "up" and c["good"] is False and c["delta"] == round(2_241_360.0 - c["previous"], 2)
    assert d["by_supplier"][0]["supplier"] == "Precision Valve Co."


def test_total_counts_a_product_once_when_two_parts_are_short(viewer):
    d = viewer.get("/api/leadership/dashboard").json()
    per_risk = sum(r["revenue_at_risk"] for r in d["top_risks"])
    assert per_risk > d["figures"]["revenue_at_risk"]  # Northway's product is short of several parts
    with _db() as db:
        risks, _ = L.shortages(db, TODAY)
        risks = [r for r in risks if not r["data_gap"]]
        combined = CH.combine([CH.downstream(db, r["part_id"], r["plant_id"], r["units_short"],
                                             date.fromisoformat(r["shortage_date"])) for r in risks])
    assert round(combined["revenue_at_risk"], 2) == d["figures"]["revenue_at_risk"]
    assert sum(c["revenue_at_risk"] for c in d["by_customer"]) == d["figures"]["revenue_at_risk"]


def test_each_refresh_records_one_snapshot_per_day(analyst):
    with _db() as db:
        n = db.scalar(select(func.count()).select_from(ExecSnapshot))
        seeded = db.scalar(select(func.count()).select_from(ExecSnapshot).where(ExecSnapshot.source == "seed"))
        assert seeded == 12 and n == 13  # twelve sample weeks and today
        queue.refresh(db, "test")
        queue.refresh(db, "test")
        assert db.scalar(select(func.count()).select_from(ExecSnapshot)) == n
        today = db.scalars(select(ExecSnapshot).where(ExecSnapshot.as_of == TODAY)).one()
        assert today.source == "refresh" and len(today.top_risks) == 4
        assert today.top_risks[0]["part_number"] == "VLV-400"
    trend = analyst.get("/api/leadership/dashboard").json()["trend"]
    dates = [p["date"] for p in trend]
    assert dates[-1] == TODAY.isoformat() and dates == sorted(dates)
    assert len(dates) == 13
    assert {p["source"] for p in trend[:-1]} == {"seed"}


# --------------------------------------------------------------------------- decision outcomes

def test_decision_outcomes(viewer):
    o = viewer.get("/api/leadership/decision-outcomes").json()
    by = {r["label"]: r for r in o["decisions"]}
    buf = by["buffer build"]
    assert buf["outcome"] == "too_early" and buf["window_end"] == "2026-12-29"
    gsk = by["Pull in 300 gaskets from Northline"]
    assert gsk["outcome"] == "fell_short" and gsk["evidence"][0] == "Stock ran out at PLT-A on Sun, Nov 15."
    brk = by["Expedite 400 brackets by air"]
    assert brk["outcome"] == "worked" and "lowest 95 on Sat, Nov 7" in brk["evidence"][0]
    assert brk["units_covered"] == 400 and brk["revenue_protected"] > 0
    vlv = next(r for r in o["decisions"] if r["part_number"] == "VLV-400")
    # judged by the replay of the past incident with the real restart date
    assert vlv["outcome"] == "fell_short" and vlv["evidence"][0].startswith("Replay with the real restart date")
    assert vlv["units_covered"] == 400
    s = o["summary"]
    assert (s["judged"], s["worked"], s["fell_short"], s["too_early"], s["no_data"]) == (3, 1, 2, 1, 0)
    assert s["success_rate_pct"] == 33 and s["revenue_protected"] == brk["revenue_protected"]
    assert s["cost"] == round(650 + 1200 + vlv["cost"], 2)


def test_outcome_needs_stock_counts_and_follows_new_ones(viewer):
    with _db() as db:
        d = db.scalars(select(Decision).where(Decision.option == "expedite", Decision.allocated_qty == 400)).one()
        did = d.id
        # a stock-out inside the window turns "worked" into "fell short"
        db.add(InventorySnapshot(part_id=d.part_id, plant_id=d.plant_id, as_of=TODAY - timedelta(days=24),
                                 usable_qty=0))
        db.commit()
    r = next(x for x in viewer.get("/api/leadership/decision-outcomes").json()["decisions"] if x["decision_id"] == did)
    assert r["outcome"] == "fell_short" and r["evidence"][0] == "Stock ran out at PLT-A on Wed, Nov 11."
    with _db() as db:
        for s in db.scalars(select(InventorySnapshot).where(InventorySnapshot.part_id == d.part_id,
                                                            InventorySnapshot.plant_id == d.plant_id,
                                                            InventorySnapshot.as_of < TODAY - timedelta(days=5))):
            db.delete(s)
        db.commit()
    r = next(x for x in viewer.get("/api/leadership/decision-outcomes").json()["decisions"] if x["decision_id"] == did)
    assert r["outcome"] == "no_data" and "cannot be checked" in r["evidence"][0]


# --------------------------------------------------------------------------- monthly report

def test_monthly_report_live_and_past(viewer):
    dec = viewer.get("/api/leadership/report").json()
    assert dec["month"] == "2026-12" and dec["live"] is True and dec["as_of"] == "2026-12-05"
    assert dec["compared_with"] == "2026-11-28"
    assert dec["summary"][0].startswith("Revenue at risk over the next 28 days is $2.24M, up ")
    assert dec["summary"][0].endswith("since Sat, Nov 28.")
    assert dec["summary"][1] == "Margin at risk is $417.2k."
    assert dec["summary"][2] == "4 parts may run short in the next 28 days, 3 of them critical."
    assert dec["summary"][3].startswith("1 more shortage rests on missing data (no stock count)")
    assert dec["summary"][4].startswith("Biggest risk: VLV-400 at PLT-A, short from Fri, Dec 25")
    assert dec["months"][:3] == ["2026-12", "2026-11", "2026-10"]
    assert dec["trend"][-1]["date"] == "2026-12-05"
    nov = viewer.get("/api/leadership/report?month=2026-11").json()
    assert nov["live"] is False and nov["as_of"] == "2026-11-28" and nov["compared_with"] == "2026-10-31"
    assert nov["figures"]["revenue_at_risk"] < dec["figures"]["revenue_at_risk"]
    assert nov["top_risks"] and nov["top_risks"][0]["part_number"] == "VLV-400"
    labels = {r["label"] for r in nov["decisions"]}
    assert "Pull in 300 gaskets from Northline" in labels  # approved in November
    assert any(i["status"] == "closed" for i in nov["incidents"])  # the Precision Valve tornado closed in November
    assert viewer.get("/api/leadership/report?month=2027-01").status_code == 422
    assert viewer.get("/api/leadership/report?month=2026-13").status_code == 422
    r = viewer.get("/api/leadership/report?month=2025-01")
    assert r.status_code == 404 and "No figures were recorded in January 2025" in r.json()["detail"]


def _check_pdf(b: bytes) -> int:
    assert b.startswith(b"%PDF-1.4") and b.rstrip().endswith(b"%%EOF")
    xref = int(re.search(rb"startxref\n(\d+)", b).group(1))
    assert b[xref:xref + 4] == b"xref"
    head = re.match(rb"xref\n0 (\d+)\n", b[xref:])
    count = int(head.group(1))
    entries = b[xref + head.end():].split(b"\n")[:count]
    for i, e in enumerate(entries[1:], start=1):
        off = int(e[:10])
        assert b[off:off + len(b"%d 0 obj" % i)] == b"%d 0 obj" % i
    return int(re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", b).group(1))


def test_report_pdf_download_is_valid_and_audited(viewer):
    r = viewer.get("/api/leadership/report.pdf?month=2026-11")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert 'filename="supply-risk-report-2026-11.pdf"' in r.headers["content-disposition"]
    assert _check_pdf(r.content) == 2
    with _db() as db:
        a = db.scalars(select(AuditLog).where(AuditLog.action == "report.download")).one()
        assert a.username == "val.viewer" and a.entity_id == "2026-11" and a.details["format"] == "pdf"


def test_report_xlsx_has_the_report_sheets(viewer):
    r = viewer.get("/api/leadership/report.xlsx")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    assert [s.get("name") for s in wb.iter(f"{{{NS['m']}}}sheet")] == [
        "Summary", "Top risks", "Decisions", "Incidents", "Weekly trend"]
    risks = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
    rows = risks.findall(".//m:row", NS)
    assert len(rows) == 1 + 4
    first = rows[1].findall("m:c", NS)
    assert first[0].find(".//m:t", NS).text == "VLV-400"
    # the shortage date is a real Excel date (serial number with a date style)
    assert first[4].get("s") == "5" and int(first[4].find("m:v", NS).text) == (date(2026, 12, 25) - date(1899, 12, 30)).days
    assert float(first[7].find("m:v", NS).text) == 1_460_000.0 and first[7].get("s") == "3"


# --------------------------------------------------------------------------- any table to Excel

def test_export_any_table(viewer, client):
    body = {"title": "Supplier actions", "page": "/actions",
            "columns": [{"name": "Action"}, {"name": "Due", "type": "date"}, {"name": "Cost", "type": "money"},
                        {"name": "Count", "type": "number"}],
            "rows": [["=HYPERLINK(\"http://x.example\")", "2026-12-09", 1250.5, 3],
                     ["Call\x07 Sensorix", "not a date", None, "7"]]}
    r = viewer.post("/api/export/xlsx", json=body)
    assert r.status_code == 200
    assert re.search(r'filename="supplier-actions-2026-12-05.xlsx"', r.headers["content-disposition"])
    z = zipfile.ZipFile(io.BytesIO(r.content))
    sh = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    rows = sh.findall(".//m:row", NS)
    assert rows[0].find(".//m:t", NS).text == "Supplier actions"
    assert "2 rows as shown on screen" in rows[1].find(".//m:t", NS).text
    header, r1, r2 = rows[2], rows[3], rows[4]
    assert [c.find(".//m:t", NS).text for c in header] == ["Action", "Due", "Cost", "Count"]
    c = r1.findall("m:c", NS)
    assert c[0].get("t") == "inlineStr" and c[0].find(".//m:t", NS).text.startswith("=HYPERLINK")  # text, never a formula
    assert not sh.findall(".//m:f", NS)
    assert c[1].get("s") == "5" and c[2].get("s") == "3" and c[3].find("m:v", NS).text == "3"
    c = r2.findall("m:c", NS)
    assert c[0].find(".//m:t", NS).text == "Call Sensorix"  # control character dropped
    assert c[1].get("t") == "inlineStr"  # not a date: kept as text
    assert len(c) == 3  # the empty cost is left out
    assert sh.find("m:autoFilter", NS).get("ref") == "A4:D6"  # title, note, blank line, then the header
    with _db() as db:
        a = db.scalars(select(AuditLog).where(AuditLog.action == "export.table")).one()
        assert a.username == "val.viewer" and a.details == {"page": "/actions", "rows": 2, "columns": 4}
    assert client.post("/api/export/xlsx", json=body).status_code in (401, 403)


def test_export_validation(analyst):
    ok = {"title": "T", "columns": [{"name": "A"}], "rows": [["x"]]}
    assert analyst.post("/api/export/xlsx", json=ok).status_code == 200
    assert analyst.post("/api/export/xlsx", json={**ok, "columns": []}).status_code == 422
    assert analyst.post("/api/export/xlsx", json={**ok, "columns": [{"name": "A", "type": "formula"}]}).status_code == 422
    assert analyst.post("/api/export/xlsx", json={**ok, "rows": [["x" * 32_768]]}).status_code == 422
    assert analyst.post("/api/export/xlsx", json={**ok, "rows": [[1] * 101]}).status_code == 422
    assert analyst.post("/api/export/xlsx", json={**ok, "rows": [[{"a": 1}]]}).status_code == 422
    assert analyst.post("/api/export/xlsx", json={**ok, "extra": 1}).status_code == 422


# --------------------------------------------------------------------------- writers

def test_xlsx_helpers():
    assert [xlsx.col_letter(i) for i in (0, 25, 26, 51, 701, 702)] == ["A", "Z", "AA", "AZ", "ZZ", "AAA"]
    used: set[str] = set()
    assert xlsx.sheet_name("Risks: top/10?", used) == "Risks  top 10"
    assert xlsx.sheet_name("risks  TOP 10", used) == "risks  TOP 10 (2)"
    assert len(xlsx.sheet_name("x" * 40, used)) == 31


def test_pdf_text_helpers():
    assert pdf.text_width("Hi", 10) == (722 + 222) / 100
    assert pdf.winansi("a → b ≥ c") == b"a -> b >= c"
    lines = pdf.wrap("one two three four five six", 40, 10)
    assert all(pdf.text_width(ln, 10) <= 40 for ln in lines[1:]) and " ".join(lines) == "one two three four five six"
    assert pdf.fit("A long supplier name", 50, 10).endswith("...")
    d = pdf.Doc("T")
    d.text(10, 10, "Price (USD) \\ total")
    assert b"(Price \\(USD\\) \\\\ total)" in d.pages[0][0]
    assert _check_pdf(d.render()) == 1


def test_weekly_keeps_the_last_point_of_each_week():
    pts = [{"date": d} for d in ("2026-11-30", "2026-12-02", "2026-12-05", "2026-12-07")]
    assert [p["date"] for p in L.weekly(pts)] == ["2026-12-05", "2026-12-07"]
