"""Who is calling, and may they do this?

AUTH_MODE=demo (default, local pilot): the caller names a seeded user in the
X-Demo-User header. No passwords. Never expose this mode beyond localhost.

AUTH_MODE=oidc: the caller sends `Authorization: Bearer <access token>` from the
organisation's identity provider (see app/oidc.py). The demo header is refused.

Either way, roles are enforced here, server-side, on every endpoint.
"""
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, oidc
from .db import get_db
from .models import User

RANK = {"viewer": 0, "analyst": 1, "approver": 2}


def current_user(x_demo_user: str | None = Header(default=None), authorization: str | None = Header(default=None),
                 db: Session = Depends(get_db)) -> User:
    if config.auth_mode() == "oidc":
        if x_demo_user:
            raise HTTPException(401, "Demo identities are disabled; sign in with SSO")
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(401, "Sign in required", headers={"WWW-Authenticate": "Bearer"})
        return oidc.user_for(db, oidc.verify(authorization[7:].strip()))
    if not x_demo_user:
        raise HTTPException(401, "Select a demo user (X-Demo-User header)")
    u = db.scalars(select(User).where(User.username == x_demo_user, User.auth_source == "demo")).first()
    if not u:
        raise HTTPException(401, f"Unknown demo user {x_demo_user}")
    return u


def require(role: str):
    def dep(user: User = Depends(current_user)) -> User:
        if RANK[user.role] < RANK[role]:
            raise HTTPException(403, f"'{user.username}' is {user.role}; this action needs {role} permission")
        return user
    return dep
