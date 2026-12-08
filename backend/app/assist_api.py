"""AI assistance endpoints (Batch 14). Read-only: answers never change records, so every
signed-in role can use them. Saving a suggested response as a scenario goes through the normal
scenario endpoint (analysts)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from . import assist as A
from .auth import current_user
from .db import get_db
from .models import Incident, Part, Plant, User

router = APIRouter()


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=2, max_length=300)


@router.post("/api/assist/ask")
def ask(body: AskIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not body.question.strip():
        raise HTTPException(422, "ask a question")
    return A.ask(db, user, body.question.strip())


@router.get("/api/assist/examples")
def examples(_=Depends(current_user)):
    return A.EXAMPLES


@router.get("/api/assist/late-pos")
def late_pos(band: Optional[str] = None, db: Session = Depends(get_db), _=Depends(current_user)):
    if band not in (None, "", "high", "medium", "low"):
        raise HTTPException(422, "band must be high, medium or low")
    out = A.late_po_risk(db)
    if band:
        out["items"] = [x for x in out["items"] if x["band"] == band]
    return out


@router.get("/api/incidents/{iid}/summary")
def incident_summary(iid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    i = db.get(Incident, iid)
    if i is None:
        raise HTTPException(404, "incident not found")
    return A.incident_summary(db, i)


@router.get("/api/incidents/{iid}/suggest")
def suggest(iid: int, part_id: Optional[int] = None, plant_id: Optional[int] = None,
            horizon_days: int = 28, db: Session = Depends(get_db), _=Depends(current_user)):
    i = db.get(Incident, iid)
    if i is None:
        raise HTTPException(404, "incident not found")
    if not 1 <= horizon_days <= 120:
        raise HTTPException(422, "horizon_days must be 1 to 120")
    from . import chain as CH
    cust = CH.incident_customer_impact(db, i, horizon_days)
    pairs = []
    for p in cust["parts"]:
        pid = db.query(Part.id).filter(Part.part_number == p["part_number"]).scalar()
        plid = db.query(Plant.id).filter(Plant.code == p["plant_code"]).scalar()
        pairs.append({"part_id": pid, "plant_id": plid, "part_number": p["part_number"], "plant_code": p["plant_code"],
                      "first_shortage_date": p["first_shortage_date"], "peak_backlog": p["peak_backlog"]})
    pairs.sort(key=lambda p: (p["first_shortage_date"] is None, p["first_shortage_date"] or "", p["part_number"]))
    if part_id is None or plant_id is None:
        if not pairs:
            return {"pairs": [], "options": [], "left_out": [],
                    "text": "No part buys from the affected site(s): there is nothing to respond to."}
        part_id, plant_id = pairs[0]["part_id"], pairs[0]["plant_id"]
    elif not any(p["part_id"] == part_id and p["plant_id"] == plant_id for p in pairs):
        raise HTTPException(422, "that part and plant are not affected by this incident")
    return {"pairs": pairs, **A.suggest_responses(db, i, part_id, plant_id, horizon_days)}
