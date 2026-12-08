"""Batch 1: demo-reset lockdown, migrations, append-only audit, OIDC SSO."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import text

from app import db as dbmod
from app import oidc
from app import services as S

from conftest import as_user

ISS, CLIENT = "https://idp.example.test", "supplier-risk-ui"


# ------------------------------------------------------------------ demo reset

def test_reset_hidden_unless_enabled(approver, monkeypatch):
    monkeypatch.delenv("ENABLE_DEMO_RESET", raising=False)
    assert approver.post("/api/admin/reset-demo", json={"confirm": "RESET DEMO DATA"}).status_code == 404


def test_reset_needs_approver_and_phrase(analyst, approver, monkeypatch):
    monkeypatch.setenv("ENABLE_DEMO_RESET", "1")
    assert analyst.post("/api/admin/reset-demo", json={"confirm": "RESET DEMO DATA"}).status_code == 403
    assert approver.post("/api/admin/reset-demo", json={}).status_code == 400
    assert approver.post("/api/admin/reset-demo", json={"confirm": "reset"}).status_code == 400
    r = approver.post("/api/admin/reset-demo", json={"confirm": "RESET DEMO DATA"})
    assert r.status_code == 200, r.text
    assert approver.get("/api/audit/verify").json()["ok"]


def test_reset_never_available_with_sso(approver, monkeypatch):
    monkeypatch.setenv("ENABLE_DEMO_RESET", "1")
    monkeypatch.setenv("AUTH_MODE", "oidc")
    from app import config
    assert not config.demo_reset_enabled()


# ------------------------------------------------------------------ migrations

def test_models_match_migrations(client):
    """Every model change must ship with a migration: autogenerate finds no diff."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.db import Base
    with dbmod.engine.connect() as c:
        from alembic.script import ScriptDirectory
        from app.migrate import _config
        head = ScriptDirectory.from_config(_config(c)).get_current_head()
        assert c.execute(text("select version_num from alembic_version")).scalar() == head
        diff = compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
    assert diff == []


# ------------------------------------------------------------------ append-only audit

def _make_audit_rows(analyst):
    r = analyst.post("/api/incidents", json={"site_id": 1, "title": "Audit chain test", "start_date": "2026-12-05",
                                             "expected_restart_date": "2026-12-15", "restart_to_ship_days": 2})
    assert r.status_code == 200, r.text


def test_audit_rows_cannot_be_changed_or_deleted(client, analyst):
    _make_audit_rows(analyst)
    for stmt in ("UPDATE audit_log SET username = 'someone-else'", "DELETE FROM audit_log"):
        with dbmod.engine.connect() as c:
            with pytest.raises(Exception, match="append-only"):
                c.execute(text(stmt))
            c.rollback()


def test_audit_chain_detects_tampering(client, analyst, approver):
    _make_audit_rows(analyst)
    v = approver.get("/api/audit/verify").json()
    assert v["ok"] and v["checked"] >= 1
    with dbmod.SessionLocal() as s:
        rows = s.execute(text("SELECT id FROM audit_log ORDER BY id")).scalars().all()
    target = rows[len(rows) // 2]
    # Simulate someone with DDL rights bypassing the trigger.
    with dbmod.engine.begin() as c:
        if c.dialect.name == "postgresql":
            c.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
            c.execute(text("UPDATE audit_log SET username = 'mallory' WHERE id = :i"), {"i": target})
            c.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
        else:
            c.execute(text("DROP TRIGGER audit_log_no_update"))
            c.execute(text("UPDATE audit_log SET username = 'mallory' WHERE id = :i"), {"i": target})
    v = approver.get("/api/audit/verify").json()
    assert not v["ok"] and v["first_bad_id"] == target


def test_audit_chain_links_rows_in_one_transaction(client):
    with dbmod.SessionLocal() as s:
        S.audit(s, "t", "a1", "x", 1)
        S.audit(s, "t", "a2", "x", 2, {"n": 1.5})
        s.commit()
        assert S.verify_audit_chain(s)["ok"]


# ------------------------------------------------------------------ OIDC SSO

@pytest.fixture()
def sso(client, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for k, v in {"AUTH_MODE": "oidc", "OIDC_ISSUER": ISS, "OIDC_CLIENT_ID": CLIENT,
                 "OIDC_APPROVER_GROUPS": "scm-approvers", "OIDC_ANALYST_GROUPS": "scm-analysts,buyers"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(oidc, "signing_key", lambda token: key.public_key())
    monkeypatch.setattr(oidc, "discovery", lambda: {"authorization_endpoint": f"{ISS}/auth",
                                                    "token_endpoint": f"{ISS}/token", "jwks_uri": f"{ISS}/jwks"})

    def token(sub="u1", groups=(), username="kim.planner", **over):
        now = int(time.time())
        claims = {"iss": ISS, "aud": CLIENT, "sub": sub, "iat": now, "exp": now + 600,
                  "preferred_username": username, "name": username.title(), "groups": list(groups)}
        claims.update(over)
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})

    def call(method, url, tok, **kw):
        return getattr(client, method)(url, headers={"Authorization": f"Bearer {tok}"}, **kw)

    return token, call


def test_sso_config_is_public(client, sso):
    r = client.get("/api/auth/config").json()
    assert r["mode"] == "oidc" and r["client_id"] == CLIENT and r["authorization_endpoint"].startswith(ISS)


def test_sso_creates_user_and_maps_groups(client, sso):
    token, call = sso
    me = call("get", "/api/me", token(groups=["buyers"])).json()
    assert me["username"] == "kim.planner" and me["role"] == "analyst"
    log = call("get", "/api/audit", token(groups=["buyers"])).json()["items"]
    assert any(a["action"] == "sso_user_created" for a in log)


def test_sso_role_follows_idp_groups(client, sso):
    token, call = sso
    assert call("get", "/api/me", token(groups=["scm-approvers"])).json()["role"] == "approver"
    assert call("get", "/api/me", token(groups=[])).json()["role"] == "viewer"  # removed at the IdP
    log = call("get", "/api/audit", token()).json()["items"]
    assert any(a["action"] == "role_changed_by_idp" and a["details"]["to"] == "viewer" for a in log)


def test_sso_viewer_cannot_write(client, sso):
    token, call = sso
    r = call("post", "/api/incidents", token(groups=["finance"]),
             json={"site_id": 1, "title": "x", "start_date": "2026-12-05"})
    assert r.status_code == 403


@pytest.mark.parametrize("bad", [
    {"aud": "some-other-app"},
    {"iss": "https://evil.example"},
    {"exp": int(time.time()) - 3600},
])
def test_sso_rejects_bad_tokens(client, sso, bad):
    token, call = sso
    assert call("get", "/api/me", token(**bad)).status_code == 401


def test_sso_rejects_symmetric_alg_and_garbage(client, sso):
    _, call = sso
    hs = jwt.encode({"iss": ISS, "aud": CLIENT, "sub": "x", "exp": int(time.time()) + 600}, "secret" * 8, algorithm="HS256")
    assert call("get", "/api/me", hs).status_code == 401
    assert call("get", "/api/me", "not-a-token").status_code == 401
    assert client.get("/api/me").status_code == 401


def test_sso_refuses_demo_header_and_hides_user_list(client, sso):
    token, call = sso
    assert as_user(client, "pat.approver").get("/api/me").status_code == 401
    assert client.get("/api/users").status_code == 401
    assert call("get", "/api/users", token()).status_code == 200


def test_sso_username_owned_by_other_identity(client, sso):
    token, call = sso
    assert call("get", "/api/me", token(sub="a", username="dup")).status_code == 200
    assert call("get", "/api/me", token(sub="b", username="dup")).status_code == 403


def test_sso_first_login_concurrent_requests(client, sso):
    """The UI fires /api/me and /api/users together on first login; both must succeed."""
    if dbmod.engine.dialect.name == "sqlite":
        pytest.skip("in-memory SQLite shares one connection across threads; run with TEST_DATABASE_URL")
    from concurrent.futures import ThreadPoolExecutor
    token, call = sso
    tok = token(sub="race", username="race.user", groups=["buyers"])
    with ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(lambda u: call("get", u, tok).status_code, ["/api/me", "/api/users"] * 3))
    assert codes == [200] * 6
    users = [u for u in call("get", "/api/users", tok).json() if u["username"] == "race.user"]
    assert len(users) == 1
