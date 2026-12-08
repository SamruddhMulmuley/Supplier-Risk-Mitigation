"""Batch 13: comments and mentions, notifications, saved views, preferences, the approvals list."""
from datetime import timedelta

from conftest import TODAY, as_user
from test_api import gasket_outage, ids


def _decision(analyst, with_scenario=True, owner="raj.planner"):
    plants, _, parts = ids(analyst)
    body = {"part_id": parts["GSK-100"], "plant_id": plants["PLT-A"], "option": "expedite", "rationale": "fly it in",
            "owner": owner, "due_date": (TODAY + timedelta(days=3)).isoformat()}
    if with_scenario:
        src = [s for s in analyst.get("/api/sources").json()
               if s["part_number"] == "GSK-100" and s["plant_code"] == "PLT-A" and s["role"] == "alternate"][0]
        inc, sc, _ = gasket_outage(analyst, alternate_source_id=src["id"])
        body |= {"incident_id": inc["id"], "scenario_id": sc["id"], "option": "alternate_source"}
    r = analyst.post("/api/decisions", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _say(c, entity_type, entity_id, body):
    r = c.post("/api/comments", json={"entity_type": entity_type, "entity_id": entity_id, "body": body})
    assert r.status_code == 200, r.text
    return r.json()


def _unread(c):
    return c.get("/api/notifications").json()


# =========================================================================== comments and mentions

def test_mentions_and_replies_notify_the_right_people(client, analyst, approver, viewer):
    d = _decision(analyst, with_scenario=False)  # proposed by ana.buyer, owned by raj.planner
    raj = as_user(client, "raj.planner")
    c = _say(analyst, "decision", d["id"], "@pat.approver can you approve today? cc @nobody.here and email@x.example")
    assert c["mentions"] == ["pat.approver"] and c["author_name"] == "Ana Ortiz" and c["can_edit"]
    pat = _unread(approver)
    assert pat["unread"] == 1 and pat["items"][0]["kind"] == "mention"
    assert pat["items"][0]["entity_label"] == f"Decision #{d['id']}: expedite, GSK-100 @ PLT-A"
    assert pat["items"][0]["link"] == f"/approvals?decision={d['id']}"
    assert _unread(raj)["items"][0]["kind"] == "reply"  # the owner follows the decision
    assert _unread(analyst)["unread"] == 0  # never notified of your own comment

    # Pat replies: Ana (proposer and earlier commenter) gets one notification, not two; Raj too
    _say(approver, "decision", d["id"], "Yes, @ana.buyer: approving after lunch")
    ana = _unread(analyst)
    assert ana["unread"] == 1 and ana["items"][0]["kind"] == "mention"
    assert _unread(raj)["unread"] == 2
    # someone mentioned once follows the discussion from then on
    _say(raj, "decision", d["id"], "Freight booked for Thursday")
    assert approver.get("/api/notifications").json()["items"][0]["kind"] == "reply"
    approver.post("/api/notifications/read", json={"all": True})

    # opening the thread marks it read
    t = approver.get(f"/api/comments?entity_type=decision&entity_id={d['id']}").json()
    assert [x["author"] for x in t["comments"]] == ["ana.buyer", "pat.approver", "raj.planner"] and t["can_comment"]
    assert _unread(approver)["unread"] == 0
    # viewers read but don't write
    assert viewer.get(f"/api/comments?entity_type=decision&entity_id={d['id']}").json()["can_comment"] is False
    assert viewer.post("/api/comments", json={"entity_type": "decision", "entity_id": d["id"], "body": "hi"}).status_code == 403
    # mark all read
    assert raj.post("/api/notifications/read", json={"all": True}).json()["marked"] == 2  # his own comment adds none
    assert _unread(raj)["unread"] == 0

    log = approver.get("/api/audit?action=comment.create").json()["items"]
    assert next(x for x in log if x["username"] == "pat.approver")["details"]["notified"] == ["ana.buyer", "raj.planner"]


def test_comment_checks(analyst):
    d = _decision(analyst, with_scenario=False)
    post = lambda **kw: analyst.post("/api/comments", json={"entity_type": "decision", "entity_id": d["id"], "body": "x", **kw})  # noqa: E731
    assert post(body="   ").status_code == 422
    assert post(body="x" * 4001).status_code == 422
    assert post(entity_type="supplier").status_code == 422
    assert post(entity_id=99999).status_code == 404
    assert post(extra=1).status_code == 422


def test_edit_and_delete_rules(client, analyst, approver):
    plants, sites, _ = ids(analyst)
    inc = analyst.post("/api/incidents", json={"site_id": sites["ACME-MTY"], "title": "Press fire",
                                               "start_date": TODAY.isoformat()}).json()
    raj = as_user(client, "raj.planner")
    c = _say(analyst, "incident", inc["id"], "First look: press 3 down")
    # only the author edits
    assert raj.patch(f"/api/comments/{c['id']}", json={"body": "hijack"}).status_code == 403
    e = analyst.patch(f"/api/comments/{c['id']}", json={"body": "First look: press 3 down, @raj.planner please check"}).json()
    assert e["edited_at"] and e["mentions"] == ["raj.planner"]
    assert _unread(raj)["items"][0]["kind"] == "mention"  # newly mentioned by the edit
    analyst.patch(f"/api/comments/{c['id']}", json={"body": "First look: press 3 down, @raj.planner please check!"})
    assert _unread(raj)["unread"] == 1  # mentioned once, not again for each edit
    assert approver.get("/api/audit?action=comment.edit").json()["items"][-1]["details"]["before"] == "First look: press 3 down"

    # another analyst can't delete; an approver can (moderation); the thread keeps its place
    assert raj.delete(f"/api/comments/{c['id']}").status_code == 403
    gone = approver.delete(f"/api/comments/{c['id']}").json()
    assert gone["deleted"] and gone["body"] == "" and gone["deleted_by"] == "pat.approver"
    assert _unread(raj)["unread"] == 0  # its notifications go too
    t = analyst.get(f"/api/comments?entity_type=incident&entity_id={inc['id']}").json()["comments"]
    assert len(t) == 1 and t[0]["deleted"] and not t[0]["can_edit"]
    assert analyst.patch(f"/api/comments/{c['id']}", json={"body": "back"}).status_code == 404
    assert approver.get("/api/audit?action=comment.delete").json()["items"][0]["details"]["body"].startswith("First look")


def test_comment_counts_on_decisions_and_mentions_in_the_morning_summary(analyst, approver):
    d = _decision(analyst, with_scenario=False)
    _say(analyst, "decision", d["id"], "@pat.approver please look")
    _say(analyst, "decision", d["id"], "second note")
    row = next(x for x in analyst.get("/api/decisions").json()["items"] if x["id"] == d["id"])
    assert row["comment_count"] == 2
    dg = approver.get("/api/digest").json()
    assert dg["counts"]["mentions"] == 1 and dg["mentions"][0]["actor_name"] == "Ana Ortiz"
    assert "Mentioned you (1)" in approver.get("/api/digest/preview").text


# =========================================================================== approvals

def test_approvals_list_for_approvers_and_for_everyone_else(client, analyst, approver, viewer):
    d = _decision(analyst)  # from a scenario: the card shows its impact
    plain = _decision(analyst, with_scenario=False)
    a = approver.get("/api/approvals").json()
    assert a["can_approve"] and [x["id"] for x in a["to_approve"]] == [d["id"], plain["id"]]  # by due date, then age
    card = next(x for x in a["to_approve"] if x["id"] == d["id"])
    assert card["incident_title"] == "Fire at Acme Monterrey press line"
    assert card["impact"]["without"] > card["impact"]["with"] >= 0 and card["impact"]["label"]
    assert next(x for x in a["to_approve"] if x["id"] == plain["id"])["impact"] is None

    one = viewer.get(f"/api/decisions/{d['id']}").json()  # any single decision, for links to its discussion
    assert one["id"] == d["id"] and one["impact"] == card["impact"]
    assert viewer.get("/api/decisions/99999").status_code == 404
    assert approver.post(f"/api/decisions/{d['id']}/approve", json={}).status_code == 200
    assert d["id"] not in [x["id"] for x in approver.get("/api/approvals").json()["to_approve"]]

    # proposer and owner see their own decisions in progress; a viewer sees none
    mine = {x["id"] for x in analyst.get("/api/approvals").json()["mine"]}
    assert {d["id"], plain["id"]} <= mine
    assert {x["id"] for x in as_user(client, "raj.planner").get("/api/approvals").json()["mine"]} >= {d["id"], plain["id"]}
    v = viewer.get("/api/approvals").json()
    assert v["can_approve"] is False and v["mine"] == []


# =========================================================================== saved views

def test_saved_views_are_personal(client, analyst, approver):
    r = analyst.post("/api/views", json={"page": "exceptions", "name": "My high", "params": "?severity=high&owner=ana.buyer&item=7&offset=50"})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["params"] == "owner=ana.buyer&severity=high"  # an open drawer and a page number are not kept
    assert analyst.post("/api/views", json={"page": "exceptions", "name": "my HIGH", "params": ""}).status_code == 409
    assert analyst.post("/api/views", json={"page": "suppliers", "name": "x"}).status_code == 422
    assert analyst.post("/api/views", json={"page": "exceptions", "name": "bad", "params": "a%3Cb=1"}).status_code == 422

    # one default per page
    d1 = analyst.post("/api/views", json={"page": "exceptions", "name": "PLT-A", "params": "plant=PLT-A", "is_default": True}).json()
    d2 = analyst.patch(f"/api/views/{v['id']}", json={"is_default": True}).json()
    views = {x["id"]: x for x in analyst.get("/api/views?page=exceptions").json()}
    assert views[d2["id"]]["is_default"] and not views[d1["id"]]["is_default"]
    assert analyst.patch(f"/api/views/{d1['id']}", json={"name": "My high"}).status_code == 409

    # someone else's views are invisible and untouchable
    assert approver.get("/api/views?page=exceptions").json() == []
    assert approver.patch(f"/api/views/{v['id']}", json={"name": "mine now"}).status_code == 404
    assert approver.delete(f"/api/views/{v['id']}").status_code == 404
    # viewers can save their own views too: they are personal, not business data
    assert as_user(client, "val.viewer").post("/api/views", json={"page": "decisions", "name": "Waiting",
                                                                  "params": "status=proposed"}).status_code == 200
    assert analyst.delete(f"/api/views/{v['id']}").json() == {"deleted": v["id"]}
    for n in range(19):
        assert analyst.post("/api/views", json={"page": "exceptions", "name": f"v{n}"}).status_code == 200
    assert analyst.post("/api/views", json={"page": "exceptions", "name": "one too many"}).status_code == 409


# =========================================================================== preferences

def test_preferences(analyst, viewer):
    p = analyst.get("/api/me/preferences").json()
    assert p["language"] is None and p["theme"] == "system" and p["languages"] == ["en", "es", "de"]
    assert analyst.put("/api/me/preferences", json={"language": "es", "theme": "dark"}).json()["language"] == "es"
    assert analyst.get("/api/me/preferences").json() | {} == {**p, "language": "es", "theme": "dark"}
    assert analyst.put("/api/me/preferences", json={"follow_browser": True}).json()["language"] is None
    assert analyst.put("/api/me/preferences", json={"language": "fr"}).status_code == 422
    assert analyst.put("/api/me/preferences", json={"theme": "neon"}).status_code == 422
    assert viewer.put("/api/me/preferences", json={"theme": "dark"}).status_code == 200  # personal, so viewers too
    assert analyst.get("/api/me/preferences").json()["theme"] == "dark"  # one person's choice is not another's
