"""Team and usability (Batch 13): comments with @mentions on incidents and decisions,
notifications, saved views per person, and personal preferences (language, theme).

Rules
- Analysts and approvers comment; everyone signed in reads. Authors edit and delete their own
  comments; approvers can also delete anyone's (moderation). A deleted comment keeps its place in
  the thread with its text removed; edits and deletions are in the audit log with the old text.
- "@username" mentions a person if that user exists. Mentioned people get a "mention"
  notification. People following the thread get a "reply": everyone who commented before, plus
  for a decision its proposer and owner, and for an incident the person who recorded it.
  Nobody is notified of their own comment, and nobody gets two notifications for one comment.
- Saved views store a list page's filters (its URL query string) per person. At most 20 per page;
  one can be the default, opened when the page is opened without filters.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import services as S
from .auth import current_user, require
from .db import get_db
from .models import Comment, Decision, Incident, Notification, Part, Plant, SavedView, User, utcnow

router = APIRouter()

ENTITIES = ("incident", "decision")
MAX_BODY = 4000
MENTION = re.compile(r"(?<![\w.@])@([a-z0-9][a-z0-9._-]{1,63})", re.I)
VIEW_PAGES = ("exceptions", "incidents", "decisions", "audit")
VIEW_DROP = {"item", "offset", "tab"}  # what a view never keeps: an open drawer, a page number
MAX_VIEWS = 20
LANGUAGES = ("en", "es", "de")
THEMES = ("system", "light", "dark")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# =========================================================================== comments

def _target(db: Session, entity_type: str, entity_id: int):
    if entity_type not in ENTITIES:
        raise HTTPException(422, f"comments are on: {', '.join(ENTITIES)}")
    obj = db.get(Incident if entity_type == "incident" else Decision, entity_id)
    if obj is None:
        raise HTTPException(404, f"{entity_type} not found")
    return obj


def label(db: Session, entity_type: str, entity_id: int) -> str:
    obj = db.get(Incident if entity_type == "incident" else Decision, entity_id)
    if obj is None:
        return f"{entity_type} #{entity_id}"
    if entity_type == "incident":
        return f"Incident #{obj.id}: {obj.title}"
    part, plant = db.get(Part, obj.part_id), db.get(Plant, obj.plant_id)
    return f"Decision #{obj.id}: {obj.option.replace('_', ' ')}, {part.part_number} @ {plant.code}"


def link(entity_type: str, entity_id: int) -> str:
    return f"/incidents/{entity_id}#discussion" if entity_type == "incident" else f"/approvals?decision={entity_id}"


def mentions_in(db: Session, body: str) -> list[str]:
    names = {m.lower() for m in MENTION.findall(body)}
    if not names:
        return []
    found = db.scalars(select(User.username).where(func.lower(User.username).in_(names))).all()
    return sorted(found)


def followers(db: Session, entity_type: str, obj) -> set[str]:
    people: set[str] = set()
    for author, mentioned in db.execute(select(Comment.author, Comment.mentions).where(
            Comment.entity_type == entity_type, Comment.entity_id == obj.id, Comment.deleted_at.is_(None))):
        people.add(author)
        people.update(mentioned or [])  # being mentioned brings you into the discussion
    if entity_type == "decision":
        people |= {obj.proposed_by, obj.owner}
    else:
        people.add(obj.created_by)
    return {p for p in people if p and p != "system"}


def _names(db: Session) -> dict[str, str]:
    return dict(db.execute(select(User.username, User.display_name)).all())


def comment_out(c: Comment, user: User, names: dict[str, str]) -> dict:
    deleted = c.deleted_at is not None
    return {"id": c.id, "entity_type": c.entity_type, "entity_id": c.entity_id, "author": c.author,
            "author_name": names.get(c.author, c.author), "body": "" if deleted else c.body,
            "mentions": [] if deleted else list(c.mentions or []),
            "created_at": c.created_at.isoformat(timespec="seconds"),
            "edited_at": c.edited_at.isoformat(timespec="seconds") if c.edited_at else None,
            "deleted": deleted, "deleted_by": c.deleted_by,
            "can_edit": not deleted and c.author == user.username,
            "can_delete": not deleted and (c.author == user.username or user.role == "approver")}


def add_comment(db: Session, entity_type: str, entity_id: int, body: str, author: str) -> Comment:
    """Write the comment and its notifications (no commit)."""
    obj = _target(db, entity_type, entity_id)
    body = body.strip()
    if not body:
        raise HTTPException(422, "Write something first.")
    if len(body) > MAX_BODY:
        raise HTTPException(422, f"A comment can be at most {MAX_BODY} characters.")
    follow = followers(db, entity_type, obj)  # before this comment counts its author in
    c = Comment(entity_type=entity_type, entity_id=entity_id, author=author, body=body,
                mentions=mentions_in(db, body), created_at=utcnow())
    db.add(c)
    db.flush()
    sent = set()
    for kind, people in (("mention", c.mentions), ("reply", sorted(follow))):
        for u in people:
            if u == author or u in sent:
                continue
            sent.add(u)
            db.add(Notification(username=u, kind=kind, actor=author, comment_id=c.id, entity_type=entity_type,
                                entity_id=entity_id, created_at=utcnow()))
    S.audit(db, author, "comment.create", entity_type, entity_id,
            {"comment_id": c.id, "body": body, "mentions": c.mentions, "notified": sorted(sent)})
    return c


def comment_counts(db: Session, entity_type: str, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    return dict(db.execute(select(Comment.entity_id, func.count()).where(
        Comment.entity_type == entity_type, Comment.entity_id.in_(ids), Comment.deleted_at.is_(None))
        .group_by(Comment.entity_id)).all())


class CommentIn(_Strict):
    entity_type: str = Field(max_length=16)
    entity_id: int
    body: str = Field(max_length=MAX_BODY + 100)


class CommentEdit(_Strict):
    body: str = Field(max_length=MAX_BODY + 100)


@router.get("/api/comments")
def list_comments(entity_type: str, entity_id: int, db: Session = Depends(get_db),
                  user: User = Depends(current_user)):
    _target(db, entity_type, entity_id)
    rows = db.scalars(select(Comment).where(Comment.entity_type == entity_type, Comment.entity_id == entity_id)
                      .order_by(Comment.created_at, Comment.id)).all()
    names = _names(db)
    # opening a thread marks its notifications for this person as read
    db.execute(update(Notification).where(Notification.username == user.username,
                                          Notification.entity_type == entity_type,
                                          Notification.entity_id == entity_id,
                                          Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()
    return {"comments": [comment_out(c, user, names) for c in rows],
            "can_comment": user.role in ("analyst", "approver"),
            "people": [{"username": u, "name": n} for u, n in sorted(names.items(), key=lambda x: x[1])]}


@router.post("/api/comments")
def create_comment(body: CommentIn, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    c = add_comment(db, body.entity_type, body.entity_id, body.body, user.username)
    db.commit()
    return comment_out(c, user, _names(db))


def _own(db: Session, cid: int) -> Comment:
    c = db.get(Comment, cid)
    if c is None or c.deleted_at is not None:
        raise HTTPException(404, "comment not found")
    return c


@router.patch("/api/comments/{cid}")
def edit_comment(cid: int, body: CommentEdit, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    c = _own(db, cid)
    if c.author != user.username:
        raise HTTPException(403, "Only the author can edit a comment.")
    text = body.body.strip()
    if not text:
        raise HTTPException(422, "Write something first, or delete the comment.")
    if len(text) > MAX_BODY:
        raise HTTPException(422, f"A comment can be at most {MAX_BODY} characters.")
    if text != c.body:
        before = c.body
        c.body, c.edited_at = text, utcnow()
        old = set(c.mentions or [])
        c.mentions = mentions_in(db, text)
        new = [u for u in c.mentions if u not in old and u != user.username]
        for u in new:  # only people newly mentioned by the edit hear about it
            db.add(Notification(username=u, kind="mention", actor=user.username, comment_id=c.id,
                                entity_type=c.entity_type, entity_id=c.entity_id, created_at=utcnow()))
        S.audit(db, user.username, "comment.edit", c.entity_type, c.entity_id,
                {"comment_id": c.id, "before": before, "after": text, "newly_mentioned": new})
        db.commit()
    return comment_out(c, user, _names(db))


@router.delete("/api/comments/{cid}")
def delete_comment(cid: int, db: Session = Depends(get_db), user: User = Depends(require("analyst"))):
    c = _own(db, cid)
    if c.author != user.username and user.role != "approver":
        raise HTTPException(403, "Only the author or an approver can delete a comment.")
    S.audit(db, user.username, "comment.delete", c.entity_type, c.entity_id,
            {"comment_id": c.id, "author": c.author, "body": c.body})
    c.deleted_at, c.deleted_by = utcnow(), user.username
    db.execute(update(Notification).where(Notification.comment_id == c.id, Notification.read_at.is_(None))
               .values(read_at=utcnow()))
    db.commit()
    return comment_out(c, user, _names(db))


# =========================================================================== notifications

@router.get("/api/notifications")
def notifications(limit: int = 30, db: Session = Depends(get_db), user: User = Depends(current_user)):
    limit = max(1, min(limit, 100))
    rows = db.execute(select(Notification, Comment).join(Comment, Comment.id == Notification.comment_id)
                      .where(Notification.username == user.username)
                      .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(limit)).all()
    unread = db.scalar(select(func.count()).select_from(Notification).where(
        Notification.username == user.username, Notification.read_at.is_(None)))
    names = _names(db)
    out = []
    for n, c in rows:
        text = "" if c.deleted_at else c.body
        out.append({"id": n.id, "kind": n.kind, "actor": n.actor, "actor_name": names.get(n.actor, n.actor),
                    "entity_type": n.entity_type, "entity_id": n.entity_id,
                    "entity_label": label(db, n.entity_type, n.entity_id),
                    "excerpt": text[:160] + ("…" if len(text) > 160 else ""),
                    "created_at": n.created_at.isoformat(timespec="seconds"), "read": n.read_at is not None,
                    "link": link(n.entity_type, n.entity_id)})
    return {"unread": unread, "items": out}


def unread_mentions(db: Session, username: str) -> list[dict]:
    """Unread mentions, newest first, for the morning summary."""
    names = _names(db)
    rows = db.execute(select(Notification, Comment).join(Comment, Comment.id == Notification.comment_id)
                      .where(Notification.username == username, Notification.kind == "mention",
                             Notification.read_at.is_(None), Comment.deleted_at.is_(None))
                      .order_by(Notification.created_at.desc())).all()
    return [{"actor_name": names.get(n.actor, n.actor), "entity_label": label(db, n.entity_type, n.entity_id),
             "excerpt": c.body[:160] + ("…" if len(c.body) > 160 else ""), "link": link(n.entity_type, n.entity_id),
             "created_at": n.created_at.isoformat(timespec="seconds")} for n, c in rows]


class ReadIn(_Strict):
    ids: list[int] = Field(default_factory=list, max_length=200)
    all: bool = False


@router.post("/api/notifications/read")
def mark_read(body: ReadIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = update(Notification).where(Notification.username == user.username, Notification.read_at.is_(None))
    if not body.all:
        if not body.ids:
            return {"marked": 0}
        q = q.where(Notification.id.in_(body.ids))
    n = db.execute(q.values(read_at=utcnow())).rowcount
    db.commit()
    return {"marked": n}


# =========================================================================== saved views

def clean_params(params: str) -> str:
    """The query string with only plain filter keys kept, in a stable order."""
    params = params.lstrip("?")
    if len(params) > 1000:
        raise HTTPException(422, "Those filters are too long to save.")
    pairs = []
    for k, v in parse_qsl(params, keep_blank_values=False):
        if k in VIEW_DROP:
            continue
        if not re.fullmatch(r"[a-z_]{1,24}", k) or len(v) > 200:
            raise HTTPException(422, f"Filter {k[:24]!r} cannot be saved.")
        pairs.append((k, v))
    return urlencode(sorted(pairs))


def view_out(v: SavedView) -> dict:
    return {"id": v.id, "page": v.page, "name": v.name, "params": v.params, "is_default": v.is_default}


class ViewIn(_Strict):
    page: str = Field(max_length=32)
    name: str = Field(min_length=1, max_length=60)
    params: str = Field(default="", max_length=1000)
    is_default: bool = False


class ViewPatch(_Strict):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    params: Optional[str] = Field(default=None, max_length=1000)
    is_default: Optional[bool] = None


def _page(page: str) -> str:
    if page not in VIEW_PAGES:
        raise HTTPException(422, f"Views can be saved on: {', '.join(VIEW_PAGES)}")
    return page


def _only_default(db: Session, user: str, page: str, keep: int):
    db.execute(update(SavedView).where(SavedView.username == user, SavedView.page == page, SavedView.id != keep)
               .values(is_default=False))


@router.get("/api/views")
def list_views(page: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    _page(page)
    rows = db.scalars(select(SavedView).where(SavedView.username == user.username, SavedView.page == page)
                      .order_by(func.lower(SavedView.name))).all()
    return [view_out(v) for v in rows]


@router.post("/api/views")
def create_view(body: ViewIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    page, name = _page(body.page), body.name.strip()
    if not name:
        raise HTTPException(422, "Give the view a name.")
    n = db.scalar(select(func.count()).select_from(SavedView).where(SavedView.username == user.username,
                                                                     SavedView.page == page))
    if n >= MAX_VIEWS:
        raise HTTPException(409, f"You have {MAX_VIEWS} views on this page already: delete one first.")
    if db.scalars(select(SavedView.id).where(SavedView.username == user.username, SavedView.page == page,
                                             func.lower(SavedView.name) == name.lower())).first():
        raise HTTPException(409, "You already have a view with that name here.")
    v = SavedView(username=user.username, page=page, name=name, params=clean_params(body.params),
                  is_default=body.is_default, created_at=utcnow())
    db.add(v)
    db.flush()
    if v.is_default:
        _only_default(db, user.username, page, v.id)
    db.commit()
    return view_out(v)


def _my_view(db: Session, vid: int, user: User) -> SavedView:
    v = db.get(SavedView, vid)
    if v is None or v.username != user.username:  # someone else's view looks like a missing one
        raise HTTPException(404, "view not found")
    return v


@router.patch("/api/views/{vid}")
def update_view(vid: int, body: ViewPatch, db: Session = Depends(get_db), user: User = Depends(current_user)):
    v = _my_view(db, vid, user)
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(422, "Give the view a name.")
        clash = db.scalars(select(SavedView.id).where(SavedView.username == user.username, SavedView.page == v.page,
                                                      func.lower(SavedView.name) == name.lower(),
                                                      SavedView.id != v.id)).first()
        if clash:
            raise HTTPException(409, "You already have a view with that name here.")
        v.name = name
    if body.params is not None:
        v.params = clean_params(body.params)
    if body.is_default is not None:
        v.is_default = body.is_default
        if v.is_default:
            _only_default(db, user.username, v.page, v.id)
    db.commit()
    return view_out(v)


@router.delete("/api/views/{vid}")
def delete_view(vid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    db.delete(_my_view(db, vid, user))
    db.commit()
    return {"deleted": vid}


# =========================================================================== preferences

def prefs_out(u: User) -> dict:
    return {"language": u.language, "theme": u.theme or "system", "languages": list(LANGUAGES), "themes": list(THEMES)}


class PrefsIn(_Strict):
    language: Optional[str] = Field(default=None, max_length=8)
    follow_browser: bool = False
    theme: Optional[str] = Field(default=None, max_length=8)


@router.get("/api/me/preferences")
def get_prefs(user: User = Depends(current_user)):
    return prefs_out(user)


@router.put("/api/me/preferences")
def set_prefs(body: PrefsIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    u = db.get(User, user.id)
    if body.follow_browser:
        u.language = None
    elif body.language is not None:
        if body.language not in LANGUAGES:
            raise HTTPException(422, f"Languages: {', '.join(LANGUAGES)}")
        u.language = body.language
    if body.theme is not None:
        if body.theme not in THEMES:
            raise HTTPException(422, f"Themes: {', '.join(THEMES)}")
        u.theme = body.theme
    db.commit()
    return prefs_out(u)
