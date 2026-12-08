"""Batch 5: paging and search on growing lists, upload size limits, and the typed API contract."""
from pathlib import Path

from conftest import TODAY

from app import export_openapi


def _page_ok(body, limit, offset):
    assert set(body) >= {"items", "total", "limit", "offset"}
    assert body["limit"] == limit and body["offset"] == offset
    assert len(body["items"]) <= limit


# ------------------------------------------------------------------ paging & search

def _add_actions(analyst, n, title="Follow up item"):
    for i in range(n):
        assert analyst.post("/api/actions", json={"supplier_id": 1, "title": f"{title} {i}", "owner": "ana.buyer",
                                                  "due_date": TODAY.isoformat()}).status_code == 200


def test_audit_pages_without_gaps_or_overlap(analyst):
    _add_actions(analyst, 6)
    full = analyst.get("/api/audit?limit=200").json()
    assert full["total"] == len(full["items"]) > 6
    p1 = analyst.get("/api/audit?limit=3&offset=0").json()
    p2 = analyst.get("/api/audit?limit=3&offset=3").json()
    _page_ok(p1, 3, 0), _page_ok(p2, 3, 3)
    assert p1["total"] == p2["total"] == full["total"]
    assert [a["id"] for a in p1["items"] + p2["items"]] == [a["id"] for a in full["items"][:6]]  # newest first
    # limits are clamped, never refused
    big = analyst.get("/api/audit?limit=100000&offset=-5").json()
    assert big["limit"] == 200 and big["offset"] == 0
    assert analyst.get(f"/api/audit?offset={full['total'] + 10}").json()["items"] == []


def test_audit_search_and_filters(analyst):
    analyst.post("/api/actions", json={"supplier_id": 1, "title": "Chase zebra-striped widget PPAP",
                                       "owner": "ana.buyer", "due_date": TODAY.isoformat()})
    hit = analyst.get("/api/audit?q=zebra").json()  # inside the JSON details
    assert hit["total"] == 1 and hit["items"][0]["entity"] == "action"
    assert analyst.get("/api/audit?q=ZEBRA%20widget").json()["total"] == 1  # every word, any case
    assert analyst.get("/api/audit?q=zebra%20nomatch").json()["total"] == 0
    # LIKE wildcards are literal: "%" and "_" do not match everything
    assert analyst.get("/api/audit?q=%25").json()["total"] == 0
    assert analyst.get("/api/audit?q=ana_buyer").json()["total"] == 0  # "_" is not "any character"
    by_action = analyst.get("/api/audit?action=create&entity=action").json()
    assert by_action["total"] == 1 and "create" in by_action["actions"] and "ana.buyer" in by_action["users"]
    assert analyst.get("/api/audit?username=nobody").json()["total"] == 0


def test_actions_paging_search_and_counts(analyst, approver):
    all_open = analyst.get("/api/actions?limit=200").json()
    c = all_open["counts"]
    assert all_open["total"] == c["open"] and c["mine"] == sum(1 for a in all_open["items"] if a["owner"] == "ana.buyer")
    first = analyst.get("/api/actions?limit=2").json()
    assert first["total"] == c["open"] and len(first["items"]) == 2
    assert [a["id"] for a in first["items"]] == [a["id"] for a in all_open["items"][:2]]
    late = analyst.get("/api/actions?overdue=true&limit=200").json()
    assert late["total"] == c["overdue"] and all(a["overdue"] for a in late["items"])
    sx = analyst.get("/api/actions?q=sensorix").json()
    assert sx["total"] >= 1 and all("sensorix" in (a["supplier_name"] + a["title"]).lower() for a in sx["items"])
    # counts.mine is per caller
    assert approver.get("/api/actions").json()["counts"]["mine"] == sum(
        1 for a in all_open["items"] if a["owner"] == "pat.approver")


def test_done_actions_newest_closed_first(analyst):
    ids = [a["id"] for a in analyst.get("/api/actions?limit=200").json()["items"]
           if a["source"] != "corrective_action"][:2]  # those close themselves
    for i in ids:
        assert analyst.post(f"/api/actions/{i}/complete", json={"note": "handled"}).status_code == 200
    done = analyst.get("/api/actions?status=done").json()["items"]
    assert [a["id"] for a in done[:2]] == [ids[1], ids[0]]


def _incident(analyst, title, site_id=1):
    r = analyst.post("/api/incidents", json={"site_id": site_id, "title": title, "start_date": TODAY.isoformat(),
                                             "incident_type": "site_outage"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_incidents_paged_sorted_and_searched(analyst):
    ids = [_incident(analyst, f"Flood at plant {n}") for n in range(3)]
    _incident(analyst, "Cyber attack", site_id=2)
    r = analyst.get("/api/incidents?limit=2").json()
    assert r["total"] >= 4 and len(r["items"]) == 2 and r["items"][0]["id"] > r["items"][1]["id"]
    assert r["counts"]["open"] >= 4
    assert analyst.get("/api/incidents?q=flood").json()["total"] == 3
    asc = analyst.get("/api/incidents?q=flood&sort=id").json()["items"]
    assert [i["id"] for i in asc] == ids
    assert ids[1] in [i["id"] for i in analyst.get(f"/api/incidents?q={ids[1]}&limit=200").json()["items"]]
    assert analyst.get("/api/incidents?sort=drop table").status_code == 422


def test_decisions_paged_with_status_counts(analyst):
    r = analyst.get("/api/decisions").json()
    assert r["total"] == sum(r["counts"].values())
    for status, n in r["counts"].items():
        assert analyst.get(f"/api/decisions?status={status}&limit=200").json()["total"] == n


def test_import_batches_paged(analyst):
    for n in range(3):
        content = analyst.get("/api/imports/templates/suppliers").text + f"SUP-T{n},Test Supplier {n},DE,\n"
        assert analyst.post("/api/imports/suppliers/preview",
                            json={"filename": f"sup{n}.csv", "content": content}).status_code == 200
    r = analyst.get("/api/imports/batches?entity=suppliers&limit=2").json()
    assert r["total"] >= 3 and len(r["items"]) == 2 and r["items"][0]["filename"] == "sup2.csv"
    assert analyst.get("/api/imports/batches?q=sup1.csv").json()["total"] == 1
    info = analyst.get("/api/imports").json()
    assert "batches" not in info and info["limits"] == {"max_bytes": 5 * 1024 * 1024, "max_rows": 50000}


def test_supplier_and_part_search(analyst):
    every = analyst.get("/api/suppliers").json()
    hit = analyst.get("/api/suppliers?q=sensorix").json()
    assert [s["code"] for s in hit] == ["SENSX"] and len(every) > 1
    site = every[0]["sites"][0]
    assert every[0]["code"] in [s["code"] for s in analyst.get(f"/api/suppliers?q={site}").json()]
    parts = analyst.get("/api/parts").json()
    p = parts[0]
    assert [x["part_number"] for x in analyst.get(f"/api/parts?q={p['part_number']}").json()] == [p["part_number"]]
    assert analyst.get("/api/parts?q=zzzz-no-such").json() == []


# ------------------------------------------------------------------ upload limits

def test_import_refuses_file_over_size_limit(analyst, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "0.001")  # ~1 KB
    content = analyst.get("/api/imports/templates/suppliers").text + "".join(
        f"SUP-B{n},Big Supplier {n},DE,\n" for n in range(60))
    r = analyst.post("/api/imports/suppliers/preview", json={"filename": "big.csv", "content": content})
    assert r.status_code == 413 and "limit is" in r.json()["detail"]
    batches = analyst.get("/api/imports/batches?q=big.csv").json()
    assert batches["total"] == 0  # nothing stored


def test_import_refuses_too_many_rows(analyst, monkeypatch):
    monkeypatch.setenv("MAX_IMPORT_ROWS", "5")
    tpl = analyst.get("/api/imports/templates/suppliers").text
    ok = tpl + "".join(f"SUP-R{n},Row {n},DE,\n" for n in range(5)) + "\n\n"  # blank lines are not rows
    assert analyst.post("/api/imports/suppliers/preview", json={"content": ok}).status_code == 200
    quoted = tpl + 'SUP-Q1,"Two\nlines",DE,\n' * 5  # a quoted line break stays in one row
    assert analyst.post("/api/imports/suppliers/preview", json={"content": quoted}).status_code == 200
    r = analyst.post("/api/imports/suppliers/preview", json={"content": ok + "SUP-R9,Row 9,DE,\n"})
    assert r.status_code == 413 and "6 rows" in r.json()["detail"]


def test_request_body_limit_applies_before_parsing(client, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "0.01")  # request limit = 2 x 10 KB + 64 KB
    headers = {"X-Demo-User": "ana.buyer", "Content-Type": "application/json"}
    big = b'{"content": "' + b"x" * 200_000 + b'"}'
    r = client.post("/api/imports/suppliers/preview", content=big, headers=headers)
    assert r.status_code == 413 and "too large" in r.json()["detail"]
    # without Content-Length (chunked), the body is counted as it arrives

    def chunks():
        for _ in range(50):
            yield b"x" * 10_000
    r = client.post("/api/incidents", content=chunks(), headers=headers)
    assert r.status_code == 413
    # small bodies and GETs are unaffected
    assert client.get("/api/suppliers", headers=headers).status_code == 200


def test_filename_length_limited(analyst):
    r = analyst.post("/api/imports/suppliers/preview", json={"filename": "x" * 300, "content": "supplier_code,name\n"})
    assert r.status_code == 422


# ------------------------------------------------------------------ API contract

def test_responses_match_declared_shapes(analyst):
    """Strict schemas: an undeclared field would be a 500 here, so every typed endpoint is exercised."""
    for url in ["/api/me", "/api/users", "/api/suppliers", "/api/parts", "/api/actions?status=all",
                "/api/decisions", "/api/incidents", "/api/imports", "/api/imports/batches", "/api/audit"]:
        r = analyst.get(url)
        assert r.status_code == 200, (url, r.text[:300])


def test_frontend_openapi_export_is_current():
    path = Path(export_openapi.DEFAULT)
    assert path.exists(), "run `npm run gen:api` in frontend/"
    assert path.read_text() == export_openapi.render(), \
        "frontend/openapi.json is stale: run `npm run gen:api` in frontend/ and commit both generated files"
