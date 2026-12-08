"""Server-side paging and search for lists that grow without bound (audit log, actions,
decisions, incidents, import batches). Every paged endpoint returns the same envelope:
{"items": [...], "total": n, "limit": l, "offset": o}."""
from __future__ import annotations

from typing import Callable, Optional

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

MAX_LIMIT = 200
DEFAULT_LIMIT = 50


def clamp(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(int(limit), MAX_LIMIT)), max(0, int(offset))


def _like(term: str) -> str:
    esc = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def contains(column, word: str):
    """Case-insensitive substring match; LIKE wildcards in the word are literal."""
    return func.lower(cast(column, String)).like(_like(word.lower()), escape="\\")


def search(q, text: Optional[str], *columns, also: Optional[Callable] = None):
    """Every whitespace-separated word must appear (case-insensitive) in at least one column.
    Non-text columns (ids, JSON) are cast to text first. `also(word)` may add one more
    condition per word, e.g. a match in a related table."""
    for word in (text or "").split()[:8]:
        conds = [contains(c, word) for c in columns]
        if also is not None:
            conds.append(also(word))
        q = q.where(or_(*conds))
    return q


def page(db: Session, q, limit: int, offset: int, out: Callable, **extra) -> dict:
    limit, offset = clamp(limit, offset)
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    items = [out(x) for x in db.scalars(q.limit(limit).offset(offset))]
    return {"items": items, "total": total, "limit": limit, "offset": offset, **extra}
