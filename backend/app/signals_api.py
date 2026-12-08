"""HTTP endpoints for outside risk signals (rules in signals.py). Readings arrive through /api/imports."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import services as S, signals as SG
from .auth import current_user, require
from .db import get_db
from .models import RiskAlert, User

router = APIRouter()


def _alert(db: Session, aid: int) -> RiskAlert:
    a = db.get(RiskAlert, aid)
    if a is None:
        raise HTTPException(404, "alert not found")
    return a


@router.get("/api/signals")
def signals_overview(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return SG.overview(db, S.today())


@router.get("/api/signals/alerts")
def list_alerts(status: str = "active", db: Session = Depends(get_db), user: User = Depends(current_user)):
    """status: active (new + reviewed, default), new, reviewed, dismissed, incident or all."""
    return SG.list_alerts(db, status, S.today())


@router.get("/api/signals/alerts/{aid}")
def get_alert(aid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    a = _alert(db, aid)
    ex = SG.alert_exposure(db, a, S.today())
    return {**SG.alert_out(a, ex), "detail": ex}


class AlertNoteIn(BaseModel):
    note: str = Field(default="", max_length=2000)


@router.post("/api/signals/alerts/{aid}/incident")
def alert_incident(aid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    a = _alert(db, aid)
    i = SG.alert_to_incident(db, a, user, S.today())
    db.commit()
    return {"incident_id": i.id, **SG.alert_out(a)}


@router.post("/api/signals/alerts/{aid}/{verb}")
def triage_alert(aid: int, verb: str, body: AlertNoteIn, db: Session = Depends(get_db),
                 user: User = Depends(require("analyst"))):
    a = _alert(db, aid)
    SG.triage(db, a, user, verb, body.note)
    db.commit()
    return SG.alert_out(a, SG.alert_exposure(db, a, S.today()))
