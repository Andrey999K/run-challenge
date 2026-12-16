"""Admin API access control tests (FastAPI TestClient)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    import app.config as config_mod
    s = config_mod.load_settings()
    s.secret_key = "test"
    s.demo_mode = False
    s.database_path = tmp_path / "t.db"
    monkeypatch.setattr(config_mod, "settings", s)
    import importlib
    import app.main
    importlib.reload(app.main)
    with _tc(app.main.app) as c:
        yield c


def _tc(app):
    from starlette.testclient import TestClient
    return TestClient(app)


ADMIN_ENDPOINTS = [
    "/admin", "/admin/participants", "/admin/teams", "/admin/errors",
    "/admin/logs", "/admin/api/participants", "/admin/api/status",
    "/admin/api/aliases", "/admin/api/unparsed", "/admin/api/logs",
]


def test_public_pages_open(client):
    r = client.get("/")
    assert r.status_code == 200
    r = client.get("/api/stats")
    assert r.status_code == 200


def test_admin_endpoints_require_auth(client):
    for url in ADMIN_ENDPOINTS:
        r = client.get(url)
        assert r.status_code == 401, url


def test_admin_post_requires_auth(client):
    r = client.post("/admin/api/cell", json={})
    assert r.status_code in (401, 422)
    r = client.post("/admin/api/sync", json={"scope": "today"})
    assert r.status_code in (401, 422)


def test_login_flow(client):
    from app.auth import create_admin
    db = client.app.state.db
    create_admin(db, "admin", "secret-pass-123")
    # csrf cookie
    r = client.get("/admin/login")
    assert r.status_code == 200
    csrf = client.cookies.get("rc_csrf")
    r = client.post("/admin/login",
                    json={"username": "admin", "password": "secret-pass-123"},
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200
    r = client.get("/admin")
    assert r.status_code == 200


def test_login_wrong_password(client):
    from app.auth import create_admin
    db = client.app.state.db
    create_admin(db, "admin", "secret-pass-123")
    r = client.get("/admin/login")
    csrf = client.cookies.get("rc_csrf")
    r = client.post("/admin/login",
                    json={"username": "admin", "password": "wrong"},
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 401