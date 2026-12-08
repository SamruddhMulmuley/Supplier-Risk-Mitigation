"""Supplier evaluation (Batch 4).

* suggest_risk(): a suggested overall risk from the scored dimensions. The assessor may
  record a different final risk, but must say why (the API enforces it).
* Review policy: how soon a supplier must be reassessed depends on its final risk.
* on_time(): on-time delivery against either the original commitment or the date the
  buyer requested, inside the supplier's tolerance window.
* sync_actions(): conditions that need someone to act (a certificate expiring, a
  reassessment coming due, a critical supplier never assessed) become Actions. One
  action per condition; the system closes it when the condition is gone.

The scoring and OTD functions are pure: no database, easy to test and to explain.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (Action, ApprovedSource, Assessment, Part, QualificationEvidence, Supplier, SupplierSite,
                     utcnow)

RISK_LEVELS = ["low", "medium", "high", "critical"]

# Dimensions that most directly stop supply weigh more.
WEIGHTS = {"operational": 1.5, "quality": 1.5, "continuity": 1.5, "concentration": 1.0,
           "financial": 1.0, "compliance": 1.0, "cybersecurity": 1.0}
# Weighted average score (1 = lowest risk, 5 = highest) -> band. Upper bounds, exclusive.
BANDS = [(2.0, "low"), (3.0, "medium"), (3.75, "high")]  # 3.75 and above: critical

# Reassess at least this often, by final risk.
REVIEW_DAYS = {"critical": 90, "high": 180, "medium": 365, "low": 730}
REVIEW_WARN_DAYS = 30   # open a reassessment action this many days before it is due
CERT_WARN_DAYS = 60     # open a renewal action this many days before a certificate expires
CERT_LEAD_DAYS = 14     # ...due this many days before expiry, so there is time to chase
RESCREEN_DAYS = 365     # trade-compliance screening is repeated at least yearly (Batch 15)

COMPLIANCE_LABEL = {"clear": "Screened: clear", "review": "Screening: open question", "blocked": "Blocked: do not buy",
                    "not_screened": "Not screened", "overdue": "Screening out of date"}


def compliance(s: Supplier, t: date) -> dict:
    """Trade-compliance screening state of a supplier: denied-party lists, forced-labour laws and
    conflict minerals, as recorded by whoever screens (the app does not call a screening service)."""
    st = s.compliance_status
    due = s.compliance_screened_on + timedelta(days=RESCREEN_DAYS) if s.compliance_screened_on else None
    state = "not_screened" if st is None else st
    if st == "clear" and due is not None and due < t:
        state = "overdue"
    return {"state": state, "label": COMPLIANCE_LABEL[state], "status": st,
            "screened_on": s.compliance_screened_on.isoformat() if s.compliance_screened_on else None,
            "rescreen_due": due.isoformat() if due else None, "notes": s.compliance_notes or "",
            "usable": st != "blocked"}


# --------------------------------------------------------------------------- suggested risk

def suggest_risk(dimensions: dict) -> dict:
    """Weighted average of the 1-5 scores, mapped to a band, then raised by two floors:
    any dimension scored 5 makes it at least high; two or more make it critical.
    A single very bad dimension is never averaged away."""
    scores = {k: int(v["score"]) for k, v in dimensions.items()}
    total_w = sum(WEIGHTS.get(k, 1.0) for k in scores)
    score = round(sum(s * WEIGHTS.get(k, 1.0) for k, s in scores.items()) / total_w, 2) if total_w else 0
    band = next((name for upper, name in BANDS if score < upper), "critical")
    by_average = band
    fives = [k for k, s in scores.items() if s == 5]
    floor = None
    if len(fives) >= 2 and RISK_LEVELS.index(band) < 3:
        band, floor = "critical", f"{len(fives)} dimensions scored 5 ({', '.join(fives)})"
    elif fives and RISK_LEVELS.index(band) < 2:
        band, floor = "high", f"{fives[0]} scored 5"
    drivers = sorted(scores, key=lambda k: (-scores[k] * WEIGHTS.get(k, 1.0), k))[:3]
    return {"suggested_risk": band, "score": score, "band_by_average": by_average, "floor": floor,
            "drivers": [{"dimension": k, "score": scores[k], "weight": WEIGHTS.get(k, 1.0)} for k in drivers],
            "weights": WEIGHTS, "bands": [{"below": u, "risk": n} for u, n in BANDS] + [{"below": None, "risk": "critical"}],
            "review_days": REVIEW_DAYS}


def policy_review_due(assessed_on: date, risk: str) -> date:
    return assessed_on + timedelta(days=REVIEW_DAYS[risk])


def review_due(a: Assessment) -> date:
    """Stored date, or the policy date for assessments recorded before review dates existed."""
    return a.next_review_due or policy_review_due(a.assessed_on, a.assessed_risk)


def latest_assessments(db: Session) -> dict[int, Assessment]:
    out: dict[int, Assessment] = {}
    for a in db.scalars(select(Assessment).order_by(Assessment.assessed_on, Assessment.id)):
        out[a.supplier_id] = a  # later rows win
    return out


def review_status(a: Optional[Assessment], t: date) -> dict:
    if a is None:
        return {"next_review_due": None, "review_status": "never", "days_to_review": None}
    due = review_due(a)
    days = (due - t).days
    status = "overdue" if days < 0 else "due_soon" if days <= REVIEW_WARN_DAYS else "ok"
    return {"next_review_due": due.isoformat(), "review_status": status, "days_to_review": days}


# --------------------------------------------------------------------------- on-time delivery

def on_time(rows: Iterable, basis: str, early_days: Optional[int], late_days: int) -> dict:
    """rows have received_date and the basis date (commit_date or requested_date).
    On time = basis - early_days <= received <= basis + late_days (early_days None: no early limit).
    Rows without the basis date are excluded and counted."""
    rows = list(rows)
    have = [r for r in rows if getattr(r, basis)]
    early = late = 0
    for r in have:
        diff = (r.received_date - getattr(r, basis)).days
        if diff > (late_days or 0):
            late += 1
        elif early_days is not None and diff < -early_days:
            early += 1
    ok = len(have) - early - late
    return {"pct": round(ok / len(have) * 100, 1) if have else None, "on_time": ok, "lines": len(have),
            "early": early, "late": late, "excluded": len(rows) - len(have)}


# --------------------------------------------------------------------------- actions

def _open_auto(db: Session) -> dict[str, Action]:
    return {a.source_key: a for a in db.scalars(select(Action).where(Action.source_key.is_not(None)))}


def _close(a: Action, note: str):
    a.status, a.closed_by, a.closed_at, a.close_note = "done", "system", utcnow(), note


def sync_actions(db: Session, t: date) -> dict:
    """Create and close system actions. Idempotent: a condition has one action (its source_key),
    and a closed one is never reopened by the system. Does not commit."""
    existing = _open_auto(db)
    wanted: dict[str, dict] = {}
    sups = {s.id: s for s in db.scalars(select(Supplier))}
    sites = {s.id: s for s in db.scalars(select(SupplierSite))}

    # 1. certificates expiring within CERT_WARN_DAYS (or expired), unless a newer one of the same
    #    type (and part) at the site is valid beyond the warning window: then it is superseded.
    evidence = db.scalars(select(QualificationEvidence)).all()
    best: dict[tuple, Optional[date]] = {}
    for q in evidence:
        if q.status == "revoked":
            continue
        k = (q.site_id, q.evidence_type, q.part_id)
        cur = best.get(k, date.min)
        best[k] = None if q.expiry_date is None or cur is None else max(cur, q.expiry_date)
    horizon = t + timedelta(days=CERT_WARN_DAYS)
    for q in evidence:
        if q.expiry_date is None or q.expiry_date > horizon or q.status == "revoked":
            continue
        latest = best.get((q.site_id, q.evidence_type, q.part_id))
        if latest is None or latest > horizon:
            continue  # superseded by a certificate valid long enough
        site = sites[q.site_id]
        verb = "expired" if q.expiry_date < t else "expires"
        wanted[f"cert:{q.id}:{q.expiry_date.isoformat()}"] = dict(
            source="certificate", supplier_id=site.supplier_id, site_id=site.id,
            title=f"Renew {q.evidence_type} {q.reference} at {site.code} ({verb} {q.expiry_date.isoformat()})",
            owner=sups[site.supplier_id].owner or "unassigned",
            due_date=max(q.expiry_date - timedelta(days=CERT_LEAD_DAYS), t))

    # 2. reassessments coming due, and 3. suppliers of A-critical parts never assessed.
    latest_a = latest_assessments(db)
    crit_suppliers = set()
    for src in db.scalars(select(ApprovedSource).join(Part).where(Part.criticality == "A",
                                                                  ApprovedSource.approval_status != "disqualified")):
        crit_suppliers.add(sites[src.site_id].supplier_id)
    for sid, s in sups.items():
        a = latest_a.get(sid)
        if a is not None:
            due = review_due(a)
            if due <= t + timedelta(days=REVIEW_WARN_DAYS):
                wanted[f"review:{a.id}"] = dict(
                    source="reassessment", supplier_id=sid, site_id=a.site_id,
                    title=f"Reassess {s.name} (last {a.assessed_on.isoformat()}, {a.assessed_risk} risk)",
                    owner=a.assessor, due_date=due)
        elif sid in crit_suppliers:
            wanted[f"first:{sid}"] = dict(
                source="first_assessment", supplier_id=sid, site_id=None,
                title=f"Complete a first risk assessment for {s.name} (supplies A-critical parts)",
                owner=s.owner or "unassigned", due_date=t + timedelta(days=REVIEW_WARN_DAYS))

    # 4. supplier corrective actions: one action per open stage (a rejection or reopening is a new one,
    #    with its new due date), owned by the corrective action's owner.
    from .models import CorrectiveAction
    for car in db.scalars(select(CorrectiveAction).where(CorrectiveAction.stage.in_(
            ("containment", "root_cause", "implementation", "verification")))):
        what = {"containment": "confirm the supplier's containment", "root_cause": "get root cause and corrective action",
                "implementation": "confirm the fix is implemented", "verification": "verify the fix worked"}[car.stage]
        wanted[f"car:{car.id}:{car.stage}:{car.rejections}"] = dict(
            source="corrective_action", supplier_id=car.supplier_id, site_id=car.site_id,
            title=f"{car.number}: {what} ({sites[car.site_id].code})", owner=car.owner,
            due_date=car.stage_due)

    # 5. outside signals: a supplier in poor financial health, a site in a sanctioned country.
    from .signals import wanted_actions
    wanted.update(wanted_actions(db, t))

    # 6b. trade-compliance screening (Batch 15): a blocked supplier, an open question, an out-of-date screening
    for sid, s in sups.items():
        c = compliance(s, t)
        if c["state"] in ("blocked", "review"):
            wanted[f"compliance:{sid}:{c['state']}:{c['screened_on']}"] = dict(
                source="compliance", supplier_id=sid, site_id=None,
                title=(f"Compliance: {s.name} is blocked ({c['notes'] or 'screening match'}): move open orders and "
                       "remove it as a backup" if c["state"] == "blocked"
                       else f"Compliance: resolve the screening question on {s.name} ({c['notes'] or 'possible match'})"),
                owner=s.owner or "unassigned", due_date=t + timedelta(days=3 if c["state"] == "blocked" else 10))
        elif c["state"] == "overdue":
            wanted[f"compliance:{sid}:overdue:{c['screened_on']}"] = dict(
                source="compliance", supplier_id=sid, site_id=None,
                title=f"Compliance: re-screen {s.name} (last screened {c['screened_on']}, yearly)",
                owner=s.owner or "unassigned", due_date=t + timedelta(days=14))

    # 6. suppliers that do not answer: an item chased ESCALATE_AFTER times goes to the buyer.
    from .portal import wanted_actions as chase_actions
    wanted.update(chase_actions(db, t))

    created = closed = 0
    for key, v in wanted.items():
        if key not in existing:
            db.add(Action(source_key=key, created_by="system", created_at=utcnow(), status="open", **v))
            created += 1
    for key, a in existing.items():
        if a.status != "open" or key in wanted:
            continue
        kind = key.split(":")[0]
        if kind == "cert":
            q = db.get(QualificationEvidence, int(key.split(":")[1]))
            if q is None:
                note = "Certificate record removed."
            elif q.expiry_date and q.expiry_date.isoformat() != key.split(":")[2]:
                note = f"Certificate renewed: {q.reference} now expires {q.expiry_date.isoformat()}."
            else:
                newer = [e for e in evidence if (e.site_id, e.evidence_type, e.part_id) == (q.site_id, q.evidence_type, q.part_id)
                         and e.id != q.id and (e.expiry_date is None or e.expiry_date > horizon)]
                note = (f"Superseded by {newer[0].reference}" + (f", valid to {newer[0].expiry_date.isoformat()}."
                        if newer[0].expiry_date else ".")) if newer else "Certificate no longer expiring."
        elif kind == "car":
            car = db.get(CorrectiveAction, int(key.split(":")[1]))
            if car is None:
                note = "Corrective action removed."
            elif car.stage == "closed":
                note = f"{car.number} closed: fix verified as effective."
            elif car.stage == "cancelled":
                note = f"{car.number} cancelled."
            elif car.stage == key.split(":")[2]:
                note = f"Response rejected: new due date {car.stage_due.isoformat() if car.stage_due else 'none'}."
            else:
                note = f"Stage done; {car.number} moved to {car.stage.replace('_', ' ')}."
        elif kind == "fin":
            from .signals import supplier_financial
            f = supplier_financial(db, a.supplier_id)
            note = (f"Financial health no longer high risk (reading of {f['latest']['as_of']})." if f["level"] != "high"
                    else f"Superseded by the reading of {f['latest']['as_of']}.")
        elif kind == "sanction":
            note = "No sanctions in the latest country reading."
        elif kind == "compliance":
            c = compliance(sups[a.supplier_id], t) if a.supplier_id in sups else None
            note = f"Screening updated: {c['label'].lower()}." if c else "Supplier removed."
        elif kind == "chase":
            note = "The supplier answered, or the item no longer needs an answer."
        elif kind == "review":
            a2 = latest_a.get(a.supplier_id)
            note = f"Reassessed on {a2.assessed_on.isoformat()} ({a2.assessed_risk} risk)." if a2 else "Reassessed."
        else:
            a2 = latest_a.get(a.supplier_id)
            note = f"Assessed on {a2.assessed_on.isoformat()}." if a2 else "No longer supplies A-critical parts."
        _close(a, note)
        closed += 1
    db.flush()
    return {"created": created, "closed": closed}


def action_out(a: Action, db: Session, t: date) -> dict:
    sup = db.get(Supplier, a.supplier_id) if a.supplier_id else None
    site = db.get(SupplierSite, a.site_id) if a.site_id else None
    return {"id": a.id, "title": a.title, "owner": a.owner, "status": a.status, "source": a.source or "manual",
            "due_date": a.due_date.isoformat() if a.due_date else None,
            "overdue": a.status == "open" and a.due_date is not None and a.due_date < t,
            "days_to_due": (a.due_date - t).days if a.due_date else None,
            "supplier_id": a.supplier_id, "supplier_name": sup.name if sup else None,
            "site_id": a.site_id, "site_code": site.code if site else None,
            "created_by": a.created_by, "created_at": a.created_at.isoformat() if a.created_at else None,
            "closed_by": a.closed_by, "closed_at": a.closed_at.isoformat() if a.closed_at else None,
            "close_note": a.close_note or ""}


def open_actions_by_supplier(db: Session) -> dict[int, int]:
    c: dict[int, int] = defaultdict(int)
    for a in db.scalars(select(Action).where(Action.status == "open")):
        if a.supplier_id:
            c[a.supplier_id] += 1
    return c
