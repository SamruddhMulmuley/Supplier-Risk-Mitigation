"""/api/v1: read-only risk data for other systems (Batch 12).

Authenticated only by an API key: `Authorization: Bearer srk_...` or `X-API-Key: srk_...`. Keys are
made on the Integrations page (approvers), shown once, stored as a hash, expire, and can be revoked.
Unknown, revoked and expired keys get the same 401. Each key may make 120 calls a minute (429 after).
The shapes below are versioned: fields are only ever added within v1.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import integrations as IG, leadership as L, queue, services as S
from .db import get_db
from .models import Action, ApiKey, ExceptionItem, Part, Plant, Supplier, SupplierSite, utcnow

router = APIRouter(prefix="/api/v1", tags=["v1: read-only API for other systems"])

MAX_LIMIT = 500


def api_key(authorization: Optional[str] = Header(default=None), x_api_key: Optional[str] = Header(default=None),
            db: Session = Depends(get_db)) -> ApiKey:
    token = x_api_key or (authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else None)
    k = IG.key_for(db, token)
    if k is None:
        raise HTTPException(401, "A valid API key is required (Authorization: Bearer srk_...).",
                            headers={"WWW-Authenticate": "Bearer"})
    if not IG.rate_ok(k.id):
        raise HTTPException(429, f"More than {IG.RATE_PER_MINUTE} calls in a minute with this key. Try again shortly.",
                            headers={"Retry-After": "60"})
    k.last_used_at, k.use_count = utcnow(), (k.use_count or 0) + 1
    db.commit()
    return k


# --------------------------------------------------------------------------- shapes

class SummaryV1(BaseModel):
    as_of: date
    revenue_at_risk: float
    revenue_unknown: bool
    margin_at_risk: float = 0.0
    parts_short: int
    data_gaps: int = 0
    parts_short_critical: int
    single_source_revenue_per_day: float
    suppliers_high_risk: int
    incidents_open: int
    exceptions_high: int
    actions_overdue: int


class ShortageV1(BaseModel):
    part_number: str
    description: str
    criticality: str
    plant_code: str
    shortage_date: Optional[date]
    units_short: Optional[float]
    uom: str
    revenue_at_risk: Optional[float]
    customers: list[str]
    suppliers: list[str]
    owner: str
    plan_status: Optional[str]
    margin_at_risk: Optional[float] = None
    data_gap: Optional[str] = None       # e.g. "no stock count on record": may not be a real shortage
    forecast_only: bool = False          # short against forecast, firm customer orders covered


class ShortagesV1(BaseModel):
    as_of: date
    horizon_days: int
    items: list[ShortageV1]


class ExceptionV1(BaseModel):
    id: int
    type: str
    severity: str
    status: str
    part_number: str
    plant_code: str
    key_date: date
    shortage_date: Optional[date]
    owner: str
    title: str
    first_seen_at: str


class ExceptionsV1(BaseModel):
    total: int
    limit: int
    offset: int
    next_offset: Optional[int]
    items: list[ExceptionV1]


class SupplierV1(BaseModel):
    code: str
    name: str
    country: str
    status: str
    risk: Optional[str]
    risk_assessed_on: Optional[date]
    financial_level: str
    open_actions: int
    sites: list[str]


class SuppliersV1(BaseModel):
    as_of: date
    items: list[SupplierV1]


# --------------------------------------------------------------------------- endpoints

@router.get("/summary", response_model=SummaryV1)
def v1_summary(db: Session = Depends(get_db), _: ApiKey = Depends(api_key)):
    """Headline risk figures today (the Leadership page's)."""
    queue.ensure_fresh(db)
    f = L.figures(db, S.today())["figures"]
    return SummaryV1(as_of=S.today(), **{k: f[k] for k in SummaryV1.model_fields if k != "as_of"})


@router.get("/shortages", response_model=ShortagesV1)
def v1_shortages(plant: Optional[str] = Query(default=None, max_length=32), db: Session = Depends(get_db),
                 _: ApiKey = Depends(api_key)):
    """Parts projected to run short in the next 28 days, largest revenue at risk first; shortages that rest
    on missing data (data_gap) come last."""
    queue.ensure_fresh(db)
    risks, _ = L.shortages(db, S.today())
    items = [ShortageV1(part_number=r["part_number"], description=r["description"], criticality=r["criticality"],
                        plant_code=r["plant_code"], shortage_date=r["shortage_date"], units_short=r["units_short"],
                        uom=r["uom"], revenue_at_risk=r["revenue_at_risk"], customers=r["customers"],
                        suppliers=r["suppliers"], owner=r["owner"], plan_status=r["plan"]["status"] if r["plan"] else None,
                        margin_at_risk=r.get("margin_at_risk"), data_gap=r.get("data_gap"),
                        forecast_only=r.get("forecast_only", False))
             for r in risks if plant is None or r["plant_code"] == plant]
    return ShortagesV1(as_of=S.today(), horizon_days=L.HORIZON_DAYS, items=items)


@router.get("/exceptions", response_model=ExceptionsV1)
def v1_exceptions(status: str = Query(default="active", pattern="^(active|all|open|acknowledged|snoozed|resolved|cleared)$"),
                  severity: Optional[str] = Query(default=None, pattern="^(high|medium|low)$"),
                  limit: int = Query(default=100, ge=1, le=MAX_LIMIT), offset: int = Query(default=0, ge=0),
                  db: Session = Depends(get_db), _: ApiKey = Depends(api_key)):
    """The Daily Exceptions queue, most urgent first. status=active means open or acknowledged."""
    queue.ensure_fresh(db)
    q = select(ExceptionItem, Part.part_number, Plant.code).join(Part, Part.id == ExceptionItem.part_id) \
        .join(Plant, Plant.id == ExceptionItem.plant_id)
    if status == "active":
        q = q.where(ExceptionItem.status.in_(queue.ACTIVE))
    elif status != "all":
        q = q.where(ExceptionItem.status == status)
    if severity:
        q = q.where(ExceptionItem.severity == severity)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rank = {"high": 0, "medium": 1, "low": 2}
    rows = db.execute(q.order_by(ExceptionItem.key_date, ExceptionItem.id)).all()
    rows.sort(key=lambda x: (x[0].key_date, rank.get(x[0].severity, 3), x[0].id))
    page = rows[offset:offset + limit]
    items = [ExceptionV1(id=it.id, type=it.type, severity=it.severity, status=it.status, part_number=pn, plant_code=pc,
                         key_date=it.key_date, shortage_date=it.shortage_date, owner=it.owner,
                         title=(it.payload or {}).get("title", it.type), first_seen_at=it.first_seen_at.isoformat(timespec="seconds"))
             for it, pn, pc in page]
    return ExceptionsV1(total=total, limit=limit, offset=offset,
                        next_offset=offset + limit if offset + limit < total else None, items=items)


@router.get("/suppliers", response_model=SuppliersV1)
def v1_suppliers(db: Session = Depends(get_db), _: ApiKey = Depends(api_key)):
    """Every supplier with its latest assessed risk, financial-health level and open actions."""
    from .evaluation import latest_assessments, open_actions_by_supplier
    from .signals import supplier_financial
    latest = latest_assessments(db)
    acts = open_actions_by_supplier(db)
    sites: dict[int, list[str]] = {}
    for s in db.scalars(select(SupplierSite).order_by(SupplierSite.code)):
        sites.setdefault(s.supplier_id, []).append(s.code)
    items = []
    for sup in db.scalars(select(Supplier).order_by(Supplier.code)):
        a = latest.get(sup.id)
        items.append(SupplierV1(code=sup.code, name=sup.name, country=sup.country or "", status=sup.status or "",
                                risk=a.assessed_risk if a else None, risk_assessed_on=a.assessed_on if a else None,
                                financial_level=supplier_financial(db, sup.id)["level"],
                                open_actions=acts.get(sup.id, 0), sites=sites.get(sup.id, [])))
    return SuppliersV1(as_of=S.today(), items=items)
