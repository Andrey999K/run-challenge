"""Admin authentication: Argon2id passwords, signed session cookies, CSRF,
login throttling."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Request, Response
from starlette.responses import JSONResponse

from .database import Database

UTC = timezone.utc
_ph = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=1)  # low-memory profile
SESSION_COOKIE = "rc_session"
CSRF_COOKIE = "rc_csrf"
SESSION_TTL_HOURS = 72

MAX_ATTEMPTS = 5
LOCKOUT_WINDOW_MIN = 15


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except VerifyMismatchError:
        return False


def create_admin(db: Database, username: str, password: str) -> bool:
    existing = db.query_one("SELECT id FROM admins WHERE username=?", (username,))
    if existing:
        return False
    db.execute(
        "INSERT INTO admins(username, password_hash) VALUES(?,?)",
        (username, hash_password(password)))
    db.commit()
    return True


def reset_password(db: Database, username: str, password: str) -> bool:
    """Reset the password of an existing admin. Single-admin panel by design."""
    row = db.query_one("SELECT id FROM admins WHERE username=?", (username,))
    if not row:
        return False
    db.execute("UPDATE admins SET password_hash=? WHERE id=?",
               (hash_password(password), row["id"]))
    db.commit()
    return True


def check_password(db: Database, username: str, password: str) -> bool:
    row = db.query_one("SELECT * FROM admins WHERE username=?", (username,))
    if not row:
        # constant-ish work to reduce username enumeration
        verify_password(password, hash_password("dummy-compare"))
        return False
    return verify_password(password, row["password_hash"])


# ------------------------------------------------------------- login throttle
def is_locked_out(db: Database, ip: str, username: str) -> bool:
    since = (datetime.now(UTC) - timedelta(minutes=LOCKOUT_WINDOW_MIN)).isoformat()
    row = db.query_one(
        "SELECT COUNT(*) AS c FROM login_attempts WHERE ip=? AND username=? "
        "AND success=0 AND created_at>?", (ip, username, since))
    return bool(row and row["c"] >= MAX_ATTEMPTS)


def log_attempt(db: Database, ip: str, username: str, success: bool) -> None:
    db.execute(
        "INSERT INTO login_attempts(ip, username, success, created_at)"
        " VALUES(?,?,?,?)",
        (ip, username, 1 if success else 0, datetime.now(UTC).isoformat()))
    # keep the table small
    db.execute(
        "DELETE FROM login_attempts WHERE created_at < ?",
        ((datetime.now(UTC) - timedelta(hours=24)).isoformat(),))
    db.commit()


# ------------------------------------------------------------------- sessions
def _sign(data: str, secret: str) -> str:
    sig = hmac.new(secret.encode(), data.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode()


def make_session_token(admin_id: int, secret: str) -> str:
    exp = int(time.time()) + SESSION_TTL_HOURS * 3600
    payload = f"{admin_id}.{exp}"
    return f"{payload}.{_sign(payload, secret)}"


def read_session_token(token: str | None, secret: str) -> int | None:
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    admin_id, exp, sig = parts
    payload = f"{admin_id}.{exp}"
    if not hmac.compare_digest(sig, _sign(payload, secret)):
        return None
    try:
        if int(exp) < time.time():
            return None
        return int(admin_id)
    except ValueError:
        return None


def current_admin_id(request: Request) -> int | None:
    secret = request.app.state.settings.secret_key
    return read_session_token(request.cookies.get(SESSION_COOKIE), secret)


def set_session(response: Response, admin_id: int, secret: str, secure: bool):
    response.set_cookie(
        SESSION_COOKIE, make_session_token(admin_id, secret),
        httponly=True, samesite="lax", secure=secure,
        max_age=SESSION_TTL_HOURS * 3600, path="/")


def clear_session(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")


# ----------------------------------------------------------------------- CSRF
def csrf_token(request: Request) -> str:
    tok = request.cookies.get(CSRF_COOKIE)
    if not tok:
        tok = secrets.token_urlsafe(24)
    return tok


def ensure_csrf_cookie(request: Request, response: Response) -> str:
    tok = request.cookies.get(CSRF_COOKIE)
    if not tok:
        tok = secrets.token_urlsafe(24)
        response.set_cookie(CSRF_COOKIE, tok, httponly=False,
                            samesite="lax", path="/")
    return tok


def check_csrf(request: Request) -> bool:
    header = request.headers.get("x-csrf-token")
    cookie = request.cookies.get(CSRF_COOKIE)
    return bool(header and cookie and hmac.compare_digest(header, cookie))


def require_admin(request: Request):
    """Return admin row or raise 401/403 via HTTPException."""
    from fastapi import HTTPException
    admin_id = current_admin_id(request)
    if admin_id is None:
        raise HTTPException(status_code=401, detail="Требуется вход")
    row = request.app.state.db.query_one("SELECT * FROM admins WHERE id=?", (admin_id,))
    if row is None:
        raise HTTPException(status_code=401, detail="Требуется вход")
    return row