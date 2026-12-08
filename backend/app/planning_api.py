"""HTTP endpoints for planning ahead (rules in planning.py)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import planning as PL, services as S
from .auth import current_user, require
from .db import get_db
from .models import Incident, StressTest, User

router = APIRouter()


class StressIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field("suppliers", pattern="^(suppliers|tier2|countries)$")
    outage_days: int = Field(14, ge=1, le=180)
    targets: Optional[list[str]] = Field(None, max_length=200)
    top_n: int = Field(PL.DEFAULT_TOP_N, ge=1, le=200)


class StressSaveIn(StressIn):
    name: str = Field(min_length=3, max_length=120)


class ActualIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: int
    actual_restart_date: Optional[str] = None


class ActualsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sites: list[ActualIn] = Field(min_length=1, max_length=50)


def _incident(db: Session, iid: int) -> Incident:
    i = db.get(Incident, iid)
    if i is None:
        raise HTTPException(404, "incident not found")
    return i


@router.get("/api/planning/stress-tests/targets")
def stress_targets(kind: str = "suppliers", db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PL.stress_targets(db, kind, S.today())


@router.post("/api/planning/stress-tests/preview")
def stress_preview(body: StressIn, db: Session = Depends(get_db), _: User = Depends(current_user)):
    """Runs a stress test without saving it (anyone may look)."""
    return PL.run_stress_test(db, body.kind, body.outage_days, S.today(), body.targets, body.top_n)


@router.post("/api/planning/stress-tests")
def stress_save(body: StressSaveIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    t = S.today()
    res = PL.run_stress_test(db, body.kind, body.outage_days, t, body.targets, body.top_n)
    x = StressTest(name=body.name.strip(), kind=body.kind, outage_days=body.outage_days, targets=res["targets"],
                   as_of=t, results={k: res[k] for k in ("rows", "together", "basis")}, created_by=user.username)
    db.add(x)
    db.flush()
    S.audit(db, user.username, "run", "stress_test", x.id,
            {"name": x.name, "kind": x.kind, "outage_days": x.outage_days, "targets": x.targets,
             "revenue_at_risk_together": res["together"]["revenue_at_risk"]})
    db.commit()
    return PL.stress_out(x, PL.previous_run(db, x))


@router.get("/api/planning/stress-tests")
def stress_list(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [PL.stress_list_row(x) for x in db.scalars(select(StressTest).order_by(StressTest.id.desc()))]


@router.get("/api/planning/stress-tests/{sid}")
def stress_get(sid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    x = db.get(StressTest, sid)
    if x is None:
        raise HTTPException(404, "stress test not found")
    return PL.stress_out(x, PL.previous_run(db, x))


@router.get("/api/planning/safety-stock")
def safety_stock(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PL.safety_stock(db, S.today())


@router.get("/api/planning/dual-sourcing")
def dual_sourcing(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PL.dual_sourcing(db, S.today())


@router.get("/api/planning/replays")
def replays(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PL.past_incidents(db)


@router.get("/api/incidents/{iid}/replay")
def incident_replay(iid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return PL.replay(db, _incident(db, iid))


@router.post("/api/incidents/{iid}/actuals")
def incident_actuals(iid: int, body: ActualsIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    """Record when each site really restarted, for the replay."""
    i = _incident(db, iid)
    changes = PL.set_actuals(db, i, [x.model_dump() for x in body.sites])
    S.audit(db, user.username, "record_actuals", "incident", iid, {"actual_restart": changes})
    db.commit()
    return PL.replay(db, i)
