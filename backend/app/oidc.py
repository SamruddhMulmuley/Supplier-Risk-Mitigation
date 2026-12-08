"""OpenID Connect (SSO) support for AUTH_MODE=oidc.

The UI signs in with Authorization Code + PKCE directly against the identity
provider and sends the access token as `Authorization: Bearer ...`. Here we:

1. verify the token's signature against the provider's JWKS (asymmetric algorithms
   only), its issuer, audience and expiry;
2. map the provider's groups to a role (approver > analyst > viewer) on every
   request, so a role change at the IdP takes effect immediately;
3. create the local user record on first login (needed for owners, audit, history).
"""
from __future__ import annotations

import time
from typing import Any

import httpx
import jwt
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .models import User, utcnow

ALLOWED_ALGS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]
LEEWAY_SECONDS = 30
_DISCOVERY_TTL = 3600
_cache: dict[str, Any] = {}


def discovery() -> dict:
    issuer = config.OIDC.issuer()
    if not issuer:
        raise HTTPException(500, "AUTH_MODE=oidc but OIDC_ISSUER is not set")
    hit = _cache.get(("disc", issuer))
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        r = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=10)
        r.raise_for_status()
        doc = r.json()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Identity provider discovery failed: {e}") from e
    _cache[("disc", issuer)] = (time.time() + _DISCOVERY_TTL, doc)
    return doc


def _jwks_client() -> jwt.PyJWKClient:
    uri = discovery()["jwks_uri"]
    c = _cache.get(("jwks", uri))
    if c is None:
        c = _cache[("jwks", uri)] = jwt.PyJWKClient(uri, cache_keys=True, lifespan=_DISCOVERY_TTL)
    return c


def signing_key(token: str):
    """Public key for this token's `kid` (tests replace this function)."""
    return _jwks_client().get_signing_key_from_jwt(token).key


def verify(token: str) -> dict:
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError:
        raise HTTPException(401, "Malformed token")
    if alg not in ALLOWED_ALGS:
        raise HTTPException(401, f"Token algorithm {alg!r} is not accepted")
    try:
        return jwt.decode(token, signing_key(token), algorithms=ALLOWED_ALGS,
                          audience=config.OIDC.audience(), issuer=config.OIDC.issuer(),
                          leeway=LEEWAY_SECONDS, options={"require": ["exp", "iss", "aud", "sub"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Session expired; sign in again")
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"Token rejected: {e}")


def _groups(claims: dict) -> set[str]:
    v = claims.get(config.OIDC.role_claim(), [])
    if isinstance(v, str):
        v = v.replace(",", " ").split()
    return {str(x) for x in v or []}


def role_for(claims: dict) -> str:
    g = _groups(claims)
    if g & set(config.OIDC.approver_groups()):
        return "approver"
    if g & set(config.OIDC.analyst_groups()):
        return "analyst"
    return "viewer"


def _username(claims: dict) -> str:
    for c in (config.OIDC.username_claim(), "preferred_username", "email", "sub"):
        if claims.get(c):
            return str(claims[c])[:64]
    raise HTTPException(401, "Token has no usable username claim")


def user_for(db: Session, claims: dict) -> User:
    from .services import audit
    subject = f"{claims['iss']}|{claims['sub']}"[:255]
    role = role_for(claims)
    u = db.scalars(select(User).where(User.external_subject == subject)).first()
    changed = False
    if u is None:
        username = _username(claims)
        u = db.scalars(select(User).where(User.username == username)).first()
        if u is not None and u.external_subject not in (None, subject):
            raise HTTPException(403, f"Username {username!r} already belongs to another SSO identity")
        try:
            if u is None:
                u = User(username=username, display_name=str(claims.get("name") or username)[:128], role=role,
                         title="", auth_source="oidc", external_subject=subject)
                db.add(u)
                audit(db, username, "sso_user_created", "user", username, {"role": role, "groups": sorted(_groups(claims))})
            else:
                prev = u.auth_source
                u.auth_source, u.external_subject = "oidc", subject
                audit(db, username, "sso_account_linked", "user", u.id, {"previous_source": prev})
            db.commit()
        except IntegrityError:
            # Another request for the same person (the UI loads several at once) created it first.
            db.rollback()
            u = db.scalars(select(User).where(User.external_subject == subject)).first()
            if u is None:
                raise HTTPException(403, f"Username {username!r} already belongs to another account")
    if u.role != role:
        audit(db, u.username, "role_changed_by_idp", "user", u.id,
              {"from": u.role, "to": role, "groups": sorted(_groups(claims))})
        u.role = role
        changed = True
    if claims.get("email") and u.email != claims["email"]:
        u.email = str(claims["email"])[:255]
        changed = True
    now = utcnow()
    if u.last_login_at is None or (now - u.last_login_at).total_seconds() > 300:
        u.last_login_at = now
        changed = True
    if changed:
        db.commit()
    return u


def public_config() -> dict:
    if config.auth_mode() != "oidc":
        return {"mode": "demo"}
    d = discovery()
    return {"mode": "oidc", "issuer": config.OIDC.issuer(), "client_id": config.OIDC.client_id(),
            "scopes": config.OIDC.scopes(), "authorization_endpoint": d["authorization_endpoint"],
            "token_endpoint": d["token_endpoint"], "end_session_endpoint": d.get("end_session_endpoint")}
