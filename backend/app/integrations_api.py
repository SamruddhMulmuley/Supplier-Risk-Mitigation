"""Internal endpoints for the Integrations page (rules in integrations.py).

Everyone signed in can see connections and their runs. Analysts can run a connection now.
Approvers create, change and test connections, and manage API keys.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import importer, integrations as IG, queue, services as S
from .auth import current_user, require
from .db import get_db
from .models import ApiKey, ConnectionRun, DataConnection, User, utcnow

router = APIRouter()


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConnectionIn(_Strict):
    name: str = Field(min_length=3, max_length=120)
    entity: str = Field(max_length=32)
    kind: str = Field(max_length=16)
    config: dict
    schedule_time: Optional[str] = Field(default=None, max_length=5)
    on_errors: str = "skip_rows"
    enabled: bool = True


class ConnectionPatch(_Strict):
    name: Optional[str] = Field(default=None, min_length=3, max_length=120)
    config: Optional[dict] = None
    schedule_time: Optional[str] = Field(default=None, max_length=5)
    clear_schedule: bool = False
    on_errors: Optional[str] = None
    enabled: Optional[bool] = None


def _get(db: Session, cid: int) -> DataConnection:
    c = db.get(DataConnection, cid)
    if c is None:
        raise HTTPException(404, "connection not found")
    return c


@router.get("/api/integrations")
def integrations_overview(db: Session = Depends(get_db), user: User = Depends(current_user)):
    now = datetime.now()
    conns = db.scalars(select(DataConnection).order_by(DataConnection.name)).all()
    return {"connections": [IG.connection_out(db, c, now) for c in conns],
            "entities": sorted(importer.TEMPLATES), "env_names": IG.env_names(),
            "import_root": str(IG.import_root()), "scheduler": "in-process" if IG._thread else "external",
            "can_manage": user.role == "approver", "can_run": user.role in ("analyst", "approver")}


@router.post("/api/integrations/connections")
def create_connection(body: ConnectionIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    try:
        cfg = IG.check_config(body.kind, body.entity, body.config, body.schedule_time, body.on_errors)
    except ValueError as e:
        raise HTTPException(422, str(e))
    c = DataConnection(name=body.name.strip(), entity=body.entity, kind=body.kind, config=cfg,
                       schedule_time=body.schedule_time, on_errors=body.on_errors, enabled=body.enabled,
                       created_by=user.username, created_at=utcnow(), updated_at=utcnow())
    db.add(c)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A connection with that name already exists.")
    S.audit(db, user.username, "connection.create", "data_connection", c.id,
            {"name": c.name, "kind": c.kind, "entity": c.entity, "config": cfg, "schedule_time": c.schedule_time})
    db.commit()
    return IG.connection_out(db, c)


@router.patch("/api/integrations/connections/{cid}")
def update_connection(cid: int, body: ConnectionPatch, db: Session = Depends(get_db),
                      user: User = Depends(require("approver"))):
    c = _get(db, cid)
    sched = None if body.clear_schedule else (body.schedule_time if body.schedule_time is not None else c.schedule_time)
    try:
        cfg = IG.check_config(c.kind, c.entity, body.config if body.config is not None else c.config, sched,
                              body.on_errors or c.on_errors)
    except ValueError as e:
        raise HTTPException(422, str(e))
    before = {"name": c.name, "config": c.config, "schedule_time": c.schedule_time, "on_errors": c.on_errors,
              "enabled": c.enabled}
    c.config, c.schedule_time = cfg, sched
    if body.name is not None:
        c.name = body.name.strip()
    if body.on_errors is not None:
        c.on_errors = body.on_errors
    if body.enabled is not None:
        c.enabled = body.enabled
    c.updated_at = utcnow()
    after = {"name": c.name, "config": c.config, "schedule_time": c.schedule_time, "on_errors": c.on_errors,
             "enabled": c.enabled}
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A connection with that name already exists.")
    S.audit(db, user.username, "connection.update", "data_connection", c.id,
            {k: [before[k], after[k]] for k in after if before[k] != after[k]})
    db.commit()
    return IG.connection_out(db, c)


@router.post("/api/integrations/connections/{cid}/test")
def test_connection(cid: int, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    return IG.test_connection(db, _get(db, cid))


@router.post("/api/integrations/connections/{cid}/run")
def run_now(cid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    c = _get(db, cid)
    r = IG.run_connection(db, c, "manual", user.username)
    out = {"run": IG.run_out(r)}
    if r.status in IG.GOOD:
        q = queue.refresh(db, f"connection:{c.id}", user.username)
        out["exceptions"] = {k: q[k] for k in ("new", "worsened", "cleared", "active")}
    return out


@router.get("/api/integrations/connections/{cid}/runs")
def connection_runs(cid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _get(db, cid)
    runs = db.scalars(select(ConnectionRun).where(ConnectionRun.connection_id == cid)
                      .order_by(ConnectionRun.id.desc()).limit(50)).all()
    return [IG.run_out(r) for r in runs]


# --------------------------------------------------------------------------- API keys

class KeyIn(_Strict):
    name: str = Field(min_length=3, max_length=120)
    days: int = Field(default=365, ge=1, le=730)


@router.get("/api/integrations/api-keys")
def list_keys(db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    return [IG.key_out(k) for k in db.scalars(select(ApiKey).order_by(ApiKey.id.desc()))]


@router.post("/api/integrations/api-keys")
def create_key(body: KeyIn, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    k, token = IG.create_key(db, body.name, body.days, user.username)
    S.audit(db, user.username, "api_key.create", "api_key", k.id,
            {"name": k.name, "prefix": k.prefix, "expires_on": k.expires_on.isoformat()})
    db.commit()
    return {**IG.key_out(k), "key": token}


@router.post("/api/integrations/api-keys/{kid}/revoke")
def revoke_key(kid: int, db: Session = Depends(get_db), user: User = Depends(require("approver"))):
    k = db.get(ApiKey, kid)
    if k is None:
        raise HTTPException(404, "API key not found")
    if k.revoked_at is None:
        k.revoked_at, k.revoked_by = utcnow(), user.username
        S.audit(db, user.username, "api_key.revoke", "api_key", k.id, {"name": k.name, "prefix": k.prefix})
        db.commit()
    return IG.key_out(k)
