"""Acceptance examples 1-3 and calculation rules, against the pure engine."""
from datetime import date, timedelta

from app import engine as E

D1 = date(2027, 1, 4)


def day(n):
    return D1 + timedelta(days=n - 1)


def flat(qty=100, days=12):
    return {day(i): qty for i in range(1, days + 1)}


def test_example1_site_outage():
    p = E.project("outage", D1, 12, 600, flat(), [])
    assert p.first_shortage_day == 7
    assert p.first_shortage_date == day(7)
    assert p.ending_backlog == 600
    # backlog is carried, not summed: 100+200+...+600 would be 2100
    assert [r.backlog for r in p.rows[6:]] == [100, 200, 300, 400, 500, 600]


def test_example2_alternate_source():
    offer = E.AlternateOffer(source_id=1, site_id=2, requested_qty=300, arrival_date=day(7), capacity_available=500,
                             approved_for_plant=True, revision_ok=True, premium_per_unit=1.20, freight_cost=180)
    sized = E.size_alternate(offer)
    p = E.project("alt", D1, 12, 600, flat(), [E.Receipt("ALT", sized.usable_qty, day(7), 2, "alternate")])
    assert p.first_shortage_day == 10
    assert p.ending_backlog == 300
    assert sized.incremental_cost_before_freight == 360.00
    assert sized.incremental_cost_total == 540.00  # freight kept separate


def test_alternate_limited_by_capacity_scope_and_revision():
    base = dict(source_id=1, site_id=2, requested_qty=600, arrival_date=day(7), capacity_available=300,
                approved_for_plant=True, revision_ok=True, premium_per_unit=1.2)
    assert E.size_alternate(E.AlternateOffer(**base)).usable_qty == 300
    assert E.size_alternate(E.AlternateOffer(**{**base, "approved_for_plant": False})).usable_qty == 0
    assert E.size_alternate(E.AlternateOffer(**{**base, "revision_ok": False})).usable_qty == 0
    unknown = E.size_alternate(E.AlternateOffer(**{**base, "capacity_available": None}))
    assert unknown.usable_qty == 600 and any("unknown" in f for f in unknown.flags)


def test_example3_backup_readiness():
    spec = E.BackupSpec(activation_days=5, production_days=4, transit_days=3, inspection_days=1,
                        tooling_ready=True, tooling_lead_days=0, revision_match=True, requalification_days=0,
                        committed_capacity=400, verified={"activation_days": True})
    r = E.backup_readiness(D1, 28, 600, flat(days=28), [], spec)
    assert r["first_uncovered_day"] == 7
    assert r["earliest_backup_usable_day"] == 14
    assert r["uncovered_days"] == 7
    assert r["uncovered_from"] == day(7).isoformat() and r["uncovered_to"] == day(13).isoformat()
    assert r["units_short_before_backup"] == 700
    statuses = {i["key"]: i["status"] for i in r["inputs"]}
    assert statuses["activation_days"] == "verified" and statuses["production_days"] == "assumed"


def test_backup_gating_uses_tooling_and_revision():
    spec = E.BackupSpec(activation_days=2, production_days=1, transit_days=1, inspection_days=0, tooling_ready=False,
                        tooling_lead_days=10, revision_match=False, requalification_days=15, committed_capacity=None)
    r = E.backup_readiness(D1, 28, 600, flat(days=28), [], spec)
    assert r["gating_constraint"] == "requalification (revision)"
    assert r["earliest_backup_usable_day"] == 1 + 15 + 2


def test_outage_blocks_site_receipts_and_restart_vs_first_usable():
    o = E.Outage(site_id=1, start=day(1), expected_restart=day(5), production_days=2, transit_days=2, inspection_days=1)
    assert o.first_usable_receipt == day(10)  # restart day 5 != first usable day 10
    receipts = [E.Receipt("A", 100, day(3), 1), E.Receipt("B", 100, day(11), 1), E.Receipt("C", 100, day(3), 2),
                E.Receipt("T", 50, day(2), 1, in_transit=True)]
    kept, blocked = E.apply_outage(receipts, o)
    assert {r.ref for r in kept} == {"B", "C"}
    assert {b["ref"] for b in blocked} == {"A", "T"}
    # in-transit restored only with a reason, and only if actually in transit
    kept2, blocked2 = E.apply_outage(receipts, o, {"T": "carrier confirmed departed before fire", "A": "x"})
    assert "T" in {r.ref for r in kept2} and "A" in {b["ref"] for b in blocked2}


def test_inbound_counted_once():
    r = E.Receipt("PO-1/1", 300, day(2))
    p = E.project("x", D1, 5, 0, {}, [r, r])
    assert p.total_receipts == 300 and p.ending_on_hand == 300
    assert p.receipts_excluded[0]["reason"].startswith("duplicate")


def test_receipts_pay_backlog_first():
    p = E.project("x", D1, 4, 0, {day(1): 100, day(2): 100}, [E.Receipt("R", 150, day(3))])
    assert p.rows[1].backlog == 200 and p.rows[2].backlog == 50 and p.ending_backlog == 50


def test_confidence_levels():
    assert E.confidence([E.InputFlag("a", "confirmed")])["level"] == "high"
    assert E.confidence([E.InputFlag("a", "confirmed"), E.InputFlag("b", "stale")])["level"] == "medium"
    assert E.confidence([E.InputFlag("a", "assumed"), E.InputFlag("b", "unknown")])["level"] == "low"
