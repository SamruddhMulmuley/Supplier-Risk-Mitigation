import os
from datetime import date

import pytest

# Fixed "today" so the seeded relative dates are deterministic: a Saturday.
os.environ["DEMO_TODAY"] = "2026-12-05"

from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbmod  # noqa: E402
from app import seed as seedmod  # noqa: E402


@pytest.fixture()
def client():
    url = os.environ.get("TEST_DATABASE_URL", "sqlite://")
    eng = dbmod.init_engine(url)
    seedmod.reset(eng)
    with dbmod.SessionLocal() as s:
        seedmod.seed(s, write_samples=False)
    from app.main import app
    with TestClient(app) as c:
        yield c


def as_user(client, username):
    class C:
        def __getattr__(self, name):
            fn = getattr(client, name)
            return lambda url, **kw: fn(url, headers={"X-Demo-User": username, **kw.pop("headers", {})}, **kw)
    return C()


@pytest.fixture()
def analyst(client):
    return as_user(client, "ana.buyer")


@pytest.fixture()
def approver(client):
    return as_user(client, "pat.approver")


@pytest.fixture()
def viewer(client):
    return as_user(client, "val.viewer")


TODAY = date(2026, 12, 5)
