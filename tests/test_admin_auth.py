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


ADMIN_PAGES = [
    "/admin", "/admin/participants", "/admin/teams", "/admin/errors", "/admin/logs",
]
ADMIN_ENDPOINTS = [
    "/admin/api/participants", "/admin/api/status",
    "/admin/api/aliases", "/admin/api/unparsed", "/admin/api/logs",
]


def test_public_pages_open(client):
    r = client.get("/")
    assert r.status_code == 200
    r = client.get("/api/stats")
    assert r.status_code == 200


def test_admin_pages_redirect_to_login(client):
    for url in ADMIN_PAGES:
        r = client.get(url, follow_redirects=False)
        assert r.status_code == 303, url
        assert r.headers["location"] == "/admin/login", url
        r = client.get(url, follow_redirects=True)
        assert r.status_code == 200 and "Вход" in r.text, url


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


def test_manual_cell_requires_reason(client):
    from app.auth import create_admin
    db = client.app.state.db
    create_admin(db, "admin", "secret-pass-123")
    r = client.get("/admin/login")
    csrf = client.cookies.get("rc_csrf")
    H = {"X-CSRF-Token": csrf}
    client.post("/admin/login",
                json={"username": "admin", "password": "secret-pass-123"},
                headers=H)
    ch = db.query_one("SELECT start_date FROM challenges ORDER BY id LIMIT 1")
    db.execute(
        "INSERT INTO participants(challenge_id, display_name, status, created_at, updated_at)"
        " VALUES((SELECT id FROM challenges ORDER BY id LIMIT 1), 'X', 'active', 't', 't')")
    db.commit()
    pid = db.query_one("SELECT id FROM participants WHERE display_name='X'")["id"]
    body = {"participant_id": pid, "result_date": ch["start_date"],
            "action": "set", "distance_km": 5}
    r = client.post("/admin/api/cell", json=body, headers=H)
    assert r.status_code == 400, r.text          # без причины — отказ
    r = client.post("/admin/api/cell",
                    json=dict(body, reason="исправил ошибочный замер"), headers=H)
    assert r.status_code == 200, r.text
    row = db.query_one("SELECT * FROM daily_results WHERE participant_id=?",
                       (pid,))
    assert row["manual_override"] == 1 and row["manual_distance_m"] == 5000


def test_reset_password(client):
    from app.auth import check_password, create_admin, reset_password
    db = client.app.state.db
    create_admin(db, "admin", "old-pass-123")
    assert check_password(db, "admin", "old-pass-123")
    assert reset_password(db, "admin", "new-pass-456")
    assert not check_password(db, "admin", "old-pass-123")
    assert check_password(db, "admin", "new-pass-456")
    assert not reset_password(db, "ghost", "x")  # несуществующий — False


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