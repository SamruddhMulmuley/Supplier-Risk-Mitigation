"""HTTP endpoints for leadership reporting (rules in leadership.py) and Excel export of any table.

Every signed-in role can read them, viewers included. Downloads are written to the audit log.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from . import leadership as L, queue, services as S
from .auth import current_user
from .db import get_db
from .models import User
from .xlsx import TYPES, workbook
from .text import plural

router = APIRouter()

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_EXPORT_ROWS = 50_000
MAX_EXPORT_COLS = 100
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()[:60] or "table"


def _file(content: bytes, media: str, name: str) -> Response:
    return Response(content, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/api/leadership/dashboard")
def leadership_dashboard(db: Session = Depends(get_db), user: User = Depends(current_user)):
    queue.ensure_fresh(db)
    return L.dashboard(db, S.today())


@router.get("/api/leadership/decision-outcomes")
def leadership_outcomes(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return L.decision_outcomes(db, S.today())


def _report(db: Session, month: Optional[str]) -> dict:
    t = S.today()
    month = month or f"{t.year:04d}-{t.month:02d}"
    if not MONTH.match(month):
        raise HTTPException(422, "month must look like 2026-11")
    queue.ensure_fresh(db)
    try:
        return L.monthly_report(db, month, t)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))


@router.get("/api/leadership/report")
def leadership_report(month: Optional[str] = Query(default=None, max_length=7), db: Session = Depends(get_db),
                      user: User = Depends(current_user)):
    rep = _report(db, month)
    return {**rep, "months": L.available_months(db, S.today())}


@router.get("/api/leadership/report.pdf")
def leadership_report_pdf(month: Optional[str] = Query(default=None, max_length=7), db: Session = Depends(get_db),
                          user: User = Depends(current_user)):
    rep = _report(db, month)
    body = L.report_pdf(rep, author=user.display_name or user.username)
    S.audit(db, user.username, "report.download", "leadership_report", rep["month"], {"format": "pdf", "as_of": rep["as_of"]})
    db.commit()
    return _file(body, "application/pdf", f"supply-risk-report-{rep['month']}.pdf")


@router.get("/api/leadership/report.xlsx")
def leadership_report_xlsx(month: Optional[str] = Query(default=None, max_length=7), db: Session = Depends(get_db),
                           user: User = Depends(current_user)):
    rep = _report(db, month)
    body = L.report_xlsx(rep)
    S.audit(db, user.username, "report.download", "leadership_report", rep["month"], {"format": "xlsx", "as_of": rep["as_of"]})
    db.commit()
    return _file(body, XLSX, f"supply-risk-report-{rep['month']}.xlsx")


# --------------------------------------------------------------------------- any table to Excel

class ColumnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=200)
    type: str = "text"

    @field_validator("type")
    @classmethod
    def _t(cls, v):
        if v not in TYPES:
            raise ValueError(f"type must be one of {', '.join(TYPES)}")
        return v


Cell = Union[None, bool, int, float, str]


class TableExportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    page: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=500)
    columns: list[ColumnIn] = Field(min_length=1, max_length=MAX_EXPORT_COLS)
    rows: list[list[Cell]] = Field(max_length=MAX_EXPORT_ROWS)

    @field_validator("rows")
    @classmethod
    def _cells(cls, rows):
        for r in rows:
            if len(r) > MAX_EXPORT_COLS:
                raise ValueError(f"at most {MAX_EXPORT_COLS} cells in a row")
            for c in r:
                if isinstance(c, str) and len(c) > 32_767:
                    raise ValueError("a cell holds at most 32,767 characters (the Excel limit)")
        return rows


@router.post("/api/export/xlsx")
def export_table(body: TableExportIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    t = S.today()
    note = body.note or f"Exported {t.isoformat()} by {user.username}" + (f" from {body.page}" if body.page else "") \
        + f" · {plural(len(body.rows), 'row')} as shown on screen"
    content = workbook([{"name": body.title, "title": body.title, "note": note,
                         "columns": [c.model_dump() for c in body.columns], "rows": body.rows}])
    S.audit(db, user.username, "export.table", "table", body.title[:64],
            {"page": body.page, "rows": len(body.rows), "columns": len(body.columns)})
    db.commit()
    return _file(content, XLSX, f"{_slug(body.title)}-{t.isoformat()}.xlsx")
