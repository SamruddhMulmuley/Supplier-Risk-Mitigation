"""Batch 10: working with suppliers (portal links, PO answers, surveys, automatic chasing)."""
from datetime import timedelta

import pytest
from conftest import TODAY, as_user

ACME, NORTH, SENSX = 1, 2, 7
PO_4512, PO_4470, PO_8800 = 4, 5, 11   # Acme unconfirmed, Acme past due, Sensorix chased three times


def _link(c, sid=ACME, **body):
    r = c.post(f"/api/suppliers/{sid}/portal-links", json={"label": "Planner inbox", **body})
    assert r.status_code == 200, r.text
    return r.json()


def _portal(client, token):
    class P:
        def __getattr__(self, name):
            fn = getattr(client, name)
            return lambda url, **kw: fn(url, headers={"X-Portal-Token": token, **kw.pop("headers", {})}, **kw)
    return P()


def _line(p, po_id):
    return next(x for x in p.get("/api/portal/po-lines").json() if x["id"] == po_id)


# --------------------------------------------------------------------------- links

def test_link_is_shown_once_and_only_its_hash_is_stored(client, analyst, viewer):
    assert viewer.post(f"/api/suppliers/{ACME}/portal-links", json={"label": "Planner inbox"}).status_code == 403
    a = _link(analyst)
    assert a["url"].endswith(f"/portal#t={a['token']}") and a["state"] == "active"
    assert a["expires_on"] == (TODAY + timedelta(days=90)).isoformat()
    card = analyst.get(f"/api/suppliers/{ACME}/portal").json()
    assert "token" not in card["links"][0] and card["links"][0]["id"] == a["id"]
    from app import db as dbmod
    from app.models import PortalAccess
    with dbmod.SessionLocal() as s:
        stored = s.get(PortalAccess, a["id"])
        assert stored.token_hash != a["token"] and len(stored.token_hash) == 64
    me = _portal(client, a["token"]).get("/api/portal/me").json()
    assert me["supplier"] == "Acme Seals & Stampings" and me["link"]["label"] == "Planner inbox"
    assert analyst.get(f"/api/suppliers/{ACME}/portal").json()["links"][0]["last_used_at"]
    assert analyst.get("/api/audit?entity=portal_link").json()["total"] == 1


@pytest.mark.parametrize("body", [{"label": "x"}, {"label": "Planner", "days": 0}, {"label": "Planner", "days": 366},
                                  {"label": "Planner", "token": "abc"}])
def test_link_input_checks(analyst, body):
    assert analyst.post(f"/api/suppliers/{ACME}/portal-links", json=body).status_code == 422


def test_revoked_expired_and_unknown_links_get_the_same_answer(client, analyst):
    a = _link(analyst)
    p = _portal(client, a["token"])
    assert p.get("/api/portal/me").status_code == 200
    assert analyst.post(f"/api/portal-links/{a['id']}/revoke").json()["state"] == "revoked"
    revoked = p.get("/api/portal/me")
    unknown = _portal(client, "not-a-real-token").get("/api/portal/me")
    assert revoked.status_code == unknown.status_code == 401 and revoked.json() == unknown.json()
    assert client.get("/api/portal/me").status_code == 401  # no token at all
    short = _link(analyst, days=1)
    from app import db as dbmod
    from app.models import PortalAccess
    with dbmod.SessionLocal() as s:
        s.get(PortalAccess, short["id"]).expires_on = TODAY - timedelta(days=1)
        s.commit()
    expired = _portal(client, short["token"]).get("/api/portal/me")
    assert expired.status_code == 401 and expired.json() == revoked.json()
    assert analyst.get("/api/audit?entity=portal_link&action=revoke").json()["total"] == 1


def test_at_most_five_active_links(analyst):
    made = [_link(analyst, label=f"Link {n}") for n in range(5)]
    assert analyst.post(f"/api/suppliers/{ACME}/portal-links", json={"label": "Sixth"}).status_code == 409
    analyst.post(f"/api/portal-links/{made[0]['id']}/revoke")
    assert _link(analyst, label="Sixth")["state"] == "active"


def test_portal_sees_only_its_own_supplier(client, analyst):
    p = _portal(client, _link(analyst)["token"])
    lines = p.get("/api/portal/po-lines").json()
    assert lines and all(x["site_code"].startswith("ACME-") for x in lines)
    assert PO_8800 not in [x["id"] for x in lines]
    # another supplier's line looks the same as a line that does not exist
    other = p.post(f"/api/portal/po-lines/{PO_8800}/confirm")
    missing = p.post("/api/portal/po-lines/99999/confirm")
    assert other.status_code == missing.status_code == 404 and other.json() == missing.json()
    sensorix_survey = 1
    assert p.post(f"/api/portal/surveys/{sensorix_survey}/answer", json={
        "parts": [], "bcp": {"has_plan": False}}).status_code == 404


def test_portal_token_is_not_an_internal_login(client, analyst):
    token = _link(analyst)["token"]
    for url in ("/api/suppliers", "/api/summary", f"/api/suppliers/{ACME}/portal", "/api/chasing"):
        r = client.get(url, headers={"X-Portal-Token": token, "X-Demo-User": ""})
        assert r.status_code in (401, 403), url
    # and an internal identity is not a portal login
    assert analyst.get("/api/portal/po-lines").status_code == 401


# --------------------------------------------------------------------------- PO answers

def test_confirm_and_new_date_rules(client, analyst):
    p = _portal(client, _link(analyst)["token"])
    assert _line(p, PO_4512)["needs"] == "confirm" and _line(p, PO_4470)["needs"] == "new_date"
    # a date that has passed cannot be confirmed
    r = p.post(f"/api/portal/po-lines/{PO_4470}/confirm")
    assert r.status_code == 422 and "passed" in r.text
    url = f"/api/portal/po-lines/{PO_4470}/new-date"
    for body, msg in (({"new_date": (TODAY - timedelta(days=1)).isoformat(), "reason": "Press repair"}, "today or later"),
                      ({"new_date": (TODAY + timedelta(days=400)).isoformat(), "reason": "Press repair"}, "within a year"),
                      ({"new_date": "2026-12-03", "reason": "Press repair"}, ""),  # the current date is in the past anyway
                      ({"new_date": (TODAY + timedelta(days=4)).isoformat(), "reason": "late"}, ""),
                      ({"new_date": (TODAY + timedelta(days=4)).isoformat(), "reason": "Press repair", "qty": 1}, "")):
        bad = p.post(url, json=body)
        assert bad.status_code == 422 and msg in bad.text, body
    new = (TODAY + timedelta(days=4)).isoformat()
    ok = p.post(url, json={"new_date": new, "reason": "Press repair, parts arrive Monday"}).json()
    assert ok["line"]["commit_date"] == new and ok["line"]["confirmed"] and ok["line"]["needs"] is None
    assert ok["line"]["last_response"]["reason"] == "Press repair, parts arrive Monday"
    same = p.post(url, json={"new_date": new, "reason": "Press repair again"})
    assert same.status_code == 422 and "current date" in same.text
    from app import db as dbmod
    from app.models import POLine
    with dbmod.SessionLocal() as s:  # the buyer's view: the original date and the history are kept
        po = s.get(POLine, PO_4470)
        assert po.previous_commit_date.isoformat() == "2026-12-03" and po.original_commit_date.isoformat() == "2026-12-03"
        from sqlalchemy import select
        from app.models import POCommitHistory
        hist = s.scalars(select(POCommitHistory.commit_date).where(POCommitHistory.po_line_id == PO_4470)).all()
        assert hist[-1].isoformat() == new
    assert p.post(f"/api/portal/po-lines/{PO_4512}/confirm").json()["line"]["needs"] is None
    assert analyst.get("/api/audit?entity=po_line&action=portal_new_date").json()["items"][0]["username"] == "portal:ACME"


def test_new_date_reaches_the_buyer_and_the_erp_wins(client, analyst):
    p = _portal(client, _link(analyst)["token"])
    new = (TODAY + timedelta(days=4)).isoformat()
    p.post(f"/api/portal/po-lines/{PO_4470}/new-date", json={"new_date": new, "reason": "Press repair"})
    resp = analyst.get("/api/supplier-responses").json()
    r = resp[0]
    assert (r["po"], r["kind"], r["old_date"], r["new_date"], r["moved_days"]) == ("PO-4470/1", "new_date", "2026-12-03", new, 6)
    assert r["in_sync"] and r["acknowledged_by"] is None
    assert analyst.get("/api/summary").json()["counts"]["supplier_responses_new"] == 1
    # the exceptions queue already uses the new date: no longer past due
    ex = analyst.get("/api/exceptions?status=all").json()["exceptions"]
    assert not any(e["type"] == "po_past_due" and "PO-4470" in e["title"] and e["status"] == "open" for e in ex)
    # the next ERP file still carries the old date: the ERP wins, and the answer shows it is out of step
    content = analyst.get("/api/imports/templates/po_lines").text + \
        "PO-4470,1,BRK-200,PLT-A,ACME-MTY,300,EA,2026-11-05,2026-12-03,,yes,no,open,ana.buyer\n"
    prev = analyst.post("/api/imports/po_lines/preview", json={"filename": "erp.csv", "content": content}).json()
    analyst.post(f"/api/imports/batches/{prev['batch_id']}/commit")
    r = analyst.get("/api/supplier-responses").json()[0]
    assert r["erp_date"] == "2026-12-03" and not r["in_sync"]
    viewer = as_user(client, "val.viewer")
    assert viewer.post(f"/api/supplier-responses/{r['id']}/ack").status_code == 403
    assert analyst.post(f"/api/supplier-responses/{r['id']}/ack").json()["acknowledged_by"] == "ana.buyer"
    assert analyst.get("/api/supplier-responses").json() == []
    assert len(analyst.get("/api/supplier-responses?status=all").json()) == 1


# --------------------------------------------------------------------------- surveys

ANSWERS = {"bcp": {"has_plan": True, "last_tested": "2026-06-01", "alternate_site": "Saltillo"},
           "sub_suppliers": [{"name": "Gulf Elastomers", "city": "Houston", "country": "US", "material": "EPDM"},
                             {"name": "Mesa Wire Works", "city": "Monterrey", "country": "MX", "material": "Spring wire"}],
           "risks": "One press line for BRK-200."}


def test_survey_send_answer_review(client, analyst, viewer):
    assert viewer.post("/api/surveys", json={"supplier_id": ACME}).status_code == 403
    x = analyst.post("/api/surveys", json={"supplier_id": ACME, "due_days": 10}).json()
    assert x["status"] == "sent" and x["due_date"] == (TODAY + timedelta(days=10)).isoformat() and x["parts"]
    assert analyst.post("/api/surveys", json={"supplier_id": ACME}).status_code == 409
    p = _portal(client, _link(analyst)["token"])
    mine = p.get("/api/portal/surveys").json()
    assert [s["id"] for s in mine] == [x["id"]] and "sent_by" not in mine[0]
    src = [q["source_id"] for q in mine[0]["parts"]]
    url = f"/api/portal/surveys/{x['id']}/answer"
    # a part line that is not theirs, or a field we did not ask for
    assert p.post(url, json={**ANSWERS, "parts": [{"source_id": 9999, "capacity_per_week": 10}]}).status_code == 422
    assert p.post(url, json={**ANSWERS, "parts": [], "extra": 1}).status_code == 422
    assert p.post(url, json={**ANSWERS, "parts": [{"source_id": src[0], "utilisation_pct": 120}]}).status_code == 422
    parts = [{"source_id": s, "capacity_per_week": 50, "utilisation_pct": 95, "lead_time_days": 1} for s in src]
    done = p.post(url, json={**ANSWERS, "parts": parts}).json()
    assert done["status"] == "answered"
    assert analyst.get("/api/summary").json()["counts"]["surveys_to_review"] == 2  # with the seeded Northline one
    d = analyst.get(f"/api/surveys/{x['id']}").json()
    notes = [n for q in d["review"]["parts"] for n in q["notes"]]
    assert any("Running at 95%" in n for n in notes) and any(n.startswith("Quotes 1 d") for n in notes)
    assert [s["on_file"] for s in d["review"]["sub_suppliers"]] == [True, False]  # Gulf is on file for ACME-MTY
    # add the declared tier-2 as an unverified link, once
    site = d["sites"][0]["id"]
    added = analyst.post(f"/api/surveys/{x['id']}/tier2", json={"index": 1, "site_id": site}).json()
    assert added["review"]["sub_suppliers"][1]["on_file"]
    assert analyst.post(f"/api/surveys/{x['id']}/tier2", json={"index": 1, "site_id": site}).status_code == 409
    assert analyst.post(f"/api/surveys/{x['id']}/tier2", json={"index": 5, "site_id": site}).status_code == 404
    assert analyst.post(f"/api/surveys/{x['id']}/tier2", json={"index": 0, "site_id": 9999}).status_code == 422
    rv = analyst.post(f"/api/surveys/{x['id']}/review", json={"note": "Asked for a second press"}).json()
    assert rv["status"] == "reviewed" and rv["reviewed_by"] == "ana.buyer"
    assert analyst.post(f"/api/surveys/{x['id']}/review", json={}).status_code == 409
    assert p.post(url, json={**ANSWERS, "parts": parts}).status_code == 409  # closed once reviewed
    card = analyst.get(f"/api/suppliers/{ACME}/portal").json()
    assert card["continuity"]["alternate_site"] == "Saltillo"


def test_seeded_northline_answers_are_compared(viewer):
    d = viewer.get("/api/surveys/2").json()
    assert d["supplier"] == "Northline Gaskets" and d["status"] == "answered"
    notes = " | ".join(n for q in d["review"]["parts"] for n in q["notes"])
    assert "Could cover" in notes
    subs = {s["name"]: s["on_file"] for s in d["review"]["sub_suppliers"]}
    assert subs == {"Gulf Elastomers": True, "Lakeshore Polymers": False}


def test_cancel_survey(analyst):
    assert analyst.post("/api/surveys/2/cancel").status_code == 409  # answered
    x = analyst.post("/api/surveys/1/cancel").json()
    assert x["status"] == "cancelled"
    over = analyst.get("/api/chasing").json()
    assert not any(i["kind"] == "survey" for r in over["suppliers"] for i in r["items"])


# --------------------------------------------------------------------------- chasing

def _chasing(c):
    return {r["supplier"]: r for r in c.get("/api/chasing").json()["suppliers"]}


def test_seeded_chasing_and_escalation(analyst):
    ch = _chasing(analyst)
    sen = {i["ref"]: i for i in ch["Sensorix"]["items"]}
    assert sen["PO-8800/1"]["count"] == 3 and ch["Sensorix"]["escalated"] == 1
    acts = analyst.get("/api/actions?source=supplier_response").json()["items"]
    assert [a["title"] for a in acts] == ["No answer from Sensorix on PO-8800/1 after 3 reminders: call for a confirmation"]
    assert acts[0]["owner"] == "quinn.sqe"
    # today's messages exist already (the first refresh of the day wrote them), and running again adds nothing
    msgs = analyst.get("/api/chasing").json()["messages"]
    today = [m for m in msgs if m["chase_date"] == TODAY.isoformat()]
    assert sorted(m["supplier"] for m in today) == ["Acme Seals & Stampings", "Sensorix"]
    assert all(m["status"] == "queued" and m["to_email"].endswith(".example") for m in today)
    assert analyst.post("/api/chasing/run").json()["created"] == 0
    m = analyst.get(f"/api/chasing/{today[0]['id']}").json()
    assert "supplier portal" in m["body"] and m["items"]


def test_chase_rules_over_the_next_days(client, analyst, monkeypatch):
    from app import services as S
    for k in (1, 2):  # inside the re-chase interval: nothing new
        monkeypatch.setattr(S, "today", lambda k=k: TODAY + timedelta(days=k))
        assert analyst.post("/api/chasing/run").json()["created"] == 0
    monkeypatch.setattr(S, "today", lambda: TODAY + timedelta(days=3))
    assert analyst.post("/api/chasing/run").json()["created"] == 2
    sen = {i["ref"]: i for i in _chasing(analyst)["Sensorix"]["items"]}
    assert sen["PO-8800/1"]["count"] == 4


def test_no_email_and_auto_chase_off(client, analyst, monkeypatch):
    from app import services as S
    assert analyst.patch(f"/api/suppliers/{ACME}/portal", json={"contact_email": ""}).json()["contact_email"] == ""
    assert analyst.patch(f"/api/suppliers/{SENSX}/portal", json={"auto_chase": False}).json()["auto_chase"] is False
    assert analyst.patch(f"/api/suppliers/{ACME}/portal", json={"contact_email": "not an email"}).status_code == 422
    monkeypatch.setattr(S, "today", lambda: TODAY + timedelta(days=3))
    run = analyst.post("/api/chasing/run").json()
    assert run["created"] == 1
    new = [m for m in run["messages"] if m["chase_date"] == (TODAY + timedelta(days=3)).isoformat()]
    assert [(m["supplier"], m["status"]) for m in new] == [("Acme Seals & Stampings", "no_contact")]
    assert analyst.get("/api/audit?entity=supplier&action=update").json()["total"] >= 2


def test_write_outbox(analyst, tmp_path, monkeypatch, viewer):
    monkeypatch.setenv("CHASE_OUTBOX", str(tmp_path))
    assert viewer.post("/api/chasing/write").status_code == 403
    w = analyst.post("/api/chasing/write").json()
    assert w["written"] == 2 and w["queued"] == 0
    files = sorted(p.name for p in (tmp_path / TODAY.isoformat()).iterdir())
    assert files == ["ACME.eml", "SENSX.eml"]
    text = (tmp_path / TODAY.isoformat() / "SENSX.eml").read_text()
    assert text.startswith("To: logistics@sensorix.example\nSubject: Sensorix:") and "PO-8800/1" in text
    assert analyst.post("/api/chasing/write").json()["written"] == 0
    assert analyst.get("/api/audit?entity=chasing&action=write").json()["total"] == 2


def test_an_answer_resets_the_count_and_closes_the_escalation(client, analyst):
    p = _portal(client, _link(analyst, sid=SENSX)["token"])
    assert _line(p, PO_8800)["needs"] == "confirm"
    p.post(f"/api/portal/po-lines/{PO_8800}/confirm")
    assert "PO-8800/1" not in [i["ref"] for i in _chasing(analyst)["Sensorix"]["items"]]
    assert analyst.get("/api/actions?source=supplier_response").json()["items"] == []
    done = analyst.get("/api/actions?source=supplier_response&status=all").json()["items"]
    assert [(a["status"], a["closed_by"]) for a in done] == [("done", "system")]
    assert "answered" in done[0]["close_note"]
