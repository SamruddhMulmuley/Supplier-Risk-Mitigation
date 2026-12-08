"""DEV ONLY: a tiny OpenID Connect provider for trying AUTH_MODE=oidc locally.

    cd backend && .venv/bin/uvicorn devtools.mock_idp:app --port 9000

It signs tokens with an RSA key generated at start-up (restarting it invalidates
every session), shows a "pick a person" page instead of a password prompt, and
only redirects back to localhost. Never deploy it: point OIDC_ISSUER at your real
identity provider (Entra ID, Okta, Keycloak, Google Workspace, ...) instead.
"""
from __future__ import annotations

import base64
import hashlib
import html
import secrets
import time
from urllib.parse import urlencode, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

ISSUER = "http://localhost:9000"
KID = "mock-" + secrets.token_hex(4)
_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_codes: dict[str, dict] = {}

PEOPLE = {
    "kim.planner": {"name": "Kim Planner", "email": "kim.planner@example.test", "groups": ["scm-analysts"]},
    "lee.manager": {"name": "Lee Manager", "email": "lee.manager@example.test", "groups": ["scm-approvers"]},
    "sam.finance": {"name": "Sam Finance", "email": "sam.finance@example.test", "groups": ["finance"]},
}

app = FastAPI(title="Mock OIDC provider (dev only)")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


def _local(uri: str) -> bool:
    return urlparse(uri).hostname in ("localhost", "127.0.0.1")


@app.get("/.well-known/openid-configuration")
def discovery():
    return {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize", "token_endpoint": f"{ISSUER}/token",
            "jwks_uri": f"{ISSUER}/jwks", "end_session_endpoint": f"{ISSUER}/logout",
            "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
            "id_token_signing_alg_values_supported": ["RS256"], "subject_types_supported": ["public"]}


@app.get("/jwks")
def jwks():
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(_key.public_key(), as_dict=True)
    return {"keys": [{**jwk, "kid": KID, "use": "sig", "alg": "RS256"}]}


@app.get("/authorize", response_class=HTMLResponse)
def authorize(request: Request, client_id: str, redirect_uri: str, state: str, code_challenge: str,
              code_challenge_method: str = "S256", nonce: str = "", scope: str = "openid"):
    if not _local(redirect_uri):
        raise HTTPException(400, "mock IdP only redirects to localhost")
    if code_challenge_method != "S256":
        raise HTTPException(400, "PKCE S256 required")
    hidden = "".join(f'<input type="hidden" name="{k}" value="{html.escape(v)}">' for k, v in
                     dict(client_id=client_id, redirect_uri=redirect_uri, state=state,
                          code_challenge=code_challenge, nonce=nonce).items())
    people = "".join(
        f'<button name="who" value="{u}"><b>{p["name"]}</b><span>{u} · groups: {", ".join(p["groups"]) or "none"}</span></button>'
        for u, p in PEOPLE.items())
    return f"""<!doctype html><title>Mock sign-in</title>
<style>body{{font:15px system-ui;max-width:460px;margin:60px auto;color:#1b2430}}
.warn{{background:#fff4d6;border:1px solid #f2d48f;padding:10px 12px;border-radius:8px;font-size:13px}}
button{{display:block;width:100%;text-align:left;margin:8px 0;padding:12px 14px;border:1px solid #d5dbe3;border-radius:8px;background:#fff;cursor:pointer}}
button:hover{{border-color:#2d6cdf}} button span{{display:block;color:#5b6675;font-size:13px;margin-top:2px}}</style>
<h2>Mock identity provider</h2><p class="warn">DEV ONLY — stands in for your organisation's SSO. No passwords.</p>
<form method="post" action="/authorize">{hidden}{people}</form>"""


@app.post("/authorize")
def authorize_post(who: str = Form(), client_id: str = Form(), redirect_uri: str = Form(), state: str = Form(),
                   code_challenge: str = Form(), nonce: str = Form("")):
    if who not in PEOPLE or not _local(redirect_uri):
        raise HTTPException(400, "bad request")
    code = secrets.token_urlsafe(24)
    _codes[code] = dict(who=who, client_id=client_id, redirect_uri=redirect_uri, challenge=code_challenge,
                        nonce=nonce, exp=time.time() + 120)
    return RedirectResponse(f"{redirect_uri}?{urlencode({'code': code, 'state': state})}", status_code=303)


def _sign(claims: dict) -> str:
    return jwt.encode(claims, _key, algorithm="RS256", headers={"kid": KID})


@app.post("/token")
def token(grant_type: str = Form(), code: str = Form(), redirect_uri: str = Form(), client_id: str = Form(),
          code_verifier: str = Form()):
    c = _codes.pop(code, None)
    if grant_type != "authorization_code" or not c or c["exp"] < time.time():
        return JSONResponse({"error": "invalid_grant"}, 400)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
    if challenge != c["challenge"] or client_id != c["client_id"] or redirect_uri != c["redirect_uri"]:
        return JSONResponse({"error": "invalid_grant", "error_description": "PKCE or client mismatch"}, 400)
    p, now = PEOPLE[c["who"]], int(time.time())
    base = {"iss": ISSUER, "sub": "mock-" + c["who"], "iat": now, "exp": now + 3600,
            "preferred_username": c["who"], "name": p["name"], "email": p["email"], "groups": p["groups"]}
    return {"token_type": "Bearer", "expires_in": 3600,
            "access_token": _sign({**base, "aud": client_id, "scope": "openid profile email"}),
            "id_token": _sign({**base, "aud": client_id, "nonce": c["nonce"]})}


@app.get("/logout")
def logout(post_logout_redirect_uri: str = "", id_token_hint: str = ""):
    if post_logout_redirect_uri and _local(post_logout_redirect_uri):
        return RedirectResponse(post_logout_redirect_uri)
    return HTMLResponse("Signed out.")
