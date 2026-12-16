"""Admin panel routes and JSON API (all require an authenticated admin)."""
from datetime import date, datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from .. import auth
from ..config import APP_VERSION
from ..sync_service import SyncService, load_context

UTC = timezone.utc


def register(app: FastAPI):
    from fastapi.templating import Jinja2Templates
    templates = Jinja2Templates(directory="app/templates")

    def _admin_or_401(request: Request):
        return auth.require_admin(request)

    def _page_or_login(request: Request):
        """Admin row for HTML pages; redirect to the login page when not signed in."""
        if auth.current_admin_id(request) is None:
            return RedirectResponse("/admin/login", status_code=303)
        return auth.require_admin(request)

    def _csrf_guard(request: Request):
        if not auth.check_csrf(request):
            raise HTTPException(status_code=403, detail="CSRF-токен недействителен")

    # ---------------------------------------------------------------- pages
    @app.get("/admin", response_class=HTMLResponse)
    async def admin_dashboard(request: Request):
        admin = _page_or_login(request)
        if isinstance(admin, RedirectResponse):
            return admin
        response = templates.TemplateResponse(request, "admin/dashboard.html", {
            "request": request, "admin": admin, "version": APP_VERSION,
            "demo": app.state.settings.is_demo})
        auth.ensure_csrf_cookie(request, response)
        return response

    @app.get("/admin/participants", response_class=HTMLResponse)
    async def admin_participants_page(request: Request):
        admin = _page_or_login(request)
        if isinstance(admin, RedirectResponse):
            return admin
        return templates.TemplateResponse(request, "admin/participants.html", {
            "request": request, "admin": admin})

    @app.get("/admin/teams", response_class=HTMLResponse)
    async def admin_teams_page(request: Request):
        admin = _page_or_login(request)
        if isinstance(admin, RedirectResponse):
            return admin
        return templates.TemplateResponse(request, "admin/teams.html", {
            "request": request, "admin": admin})

    @app.get("/admin/errors", response_class=HTMLResponse)
    async def admin_errors_page(request: Request):
        admin = _page_or_login(request)
        if isinstance(admin, RedirectResponse):
            return admin
        return templates.TemplateResponse(request, "admin/errors.html", {
            "request": request, "admin": admin})

    @app.get("/admin/logs", response_class=HTMLResponse)
    async def admin_logs_page(request: Request):
        admin = _page_or_login(request)
        if isinstance(admin, RedirectResponse):
            return admin
        return templates.TemplateResponse(request, "admin/logs.html", {
            "request": request, "admin": admin})

    # ----------------------------------------------------------------- auth
    class LoginBody(BaseModel):
        username: str
        password: str

    @app.post("/admin/login")
    async def login(request: Request, body: LoginBody):
        _csrf_guard(request)
        db = app.state.db
        ip = request.client.host if request.client else "?"
        if auth.is_locked_out(db, ip, body.username):
            raise HTTPException(status_code=429,
                                detail="Слишком много попыток входа. Повторите позже.")
        ok = auth.check_password(db, body.username, body.password)
        auth.log_attempt(db, ip, body.username, ok)
        if not ok:
            return JSONResponse({"ok": False, "error": "Неверный логин или пароль"},
                                status_code=401)
        db.execute("UPDATE admins SET last_login_at=? WHERE username=?",
                   (datetime.now(UTC).isoformat(), body.username))
        db.commit()
        admin = db.query_one("SELECT * FROM admins WHERE username=?", (body.username,))
        resp = JSONResponse({"ok": True})
        auth.set_session(resp, admin["id"], app.state.settings.secret_key,
                         secure=request.url.scheme == "https")
        return resp

    @app.post("/admin/logout")
    async def logout(request: Request):
        _csrf_guard(request)
        resp = JSONResponse({"ok": True})
        auth.clear_session(resp)
        return resp

    # -------------------------------------------------------------- sync api
    class SyncBody(BaseModel):
        scope: str = Field(pattern="^(today|yesterday|date|period|all)$")
        date: str | None = None
        date_to: str | None = None
        force_closed: bool = False

    def _run_sync(request: Request, svc: SyncService, messages, **kw):
        return svc.sync(messages, **kw)

    @app.post("/admin/api/sync")
    async def api_sync(request: Request, body: SyncBody):
        _admin_or_401(request)
        _csrf_guard(request)
        svc = SyncService(app.state.db, app.state.settings)
        worker = app.state.worker
        if worker:
            worker.request_sync()
            return JSONResponse({"ok": True, "queued": True})
        if app.state.settings.is_demo:
            raise HTTPException(status_code=400,
                                detail="Демо-режим: Telegram не подключён")
        raise HTTPException(status_code=400, detail="Telegram не настроен")

    # ------------------------------------------------------- results editing
    class CellBody(BaseModel):
        participant_id: int
        result_date: str
        action: str = Field(pattern="^(set|clear|reset)$")
        distance_km: float | None = None
        reason: str = ""

    @app.post("/admin/api/cell")
    async def api_cell(request: Request, body: CellBody):
        admin = _admin_or_401(request)
        _csrf_guard(request)
        db = app.state.db
        try:
            d = date.fromisoformat(body.result_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="некорректная дата")
        ch = db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")
        if not (date.fromisoformat(ch["start_date"]) <= d <= date.fromisoformat(ch["end_date"])):
            raise HTTPException(status_code=400, detail="дата вне периода челленджа")
        if body.action in ("set", "clear") and not body.reason.strip():
            raise HTTPException(status_code=400,
                                detail="укажите причину ручной правки")
        row = db.query_one(
            "SELECT * FROM daily_results WHERE participant_id=? AND result_date=?",
            (body.participant_id, body.result_date))
        old = dict(row) if row else None
        now = datetime.now(UTC).isoformat()
        if body.action == "set":
            if body.distance_km is None or body.distance_km < 0:
                raise HTTPException(status_code=400, detail="некорректная дистанция")
            meters = int(round(body.distance_km * 1000))
            if row is None:
                participant = db.query_one("SELECT team_id FROM participants WHERE id=?",
                                           (body.participant_id,))
                db.execute(
                    "INSERT INTO daily_results(challenge_id, participant_id, team_id,"
                    " result_date, manual_distance_m, manual_override, cleared,"
                    " updated_at) VALUES(?,?,?,?,?,1,0,?)",
                    (ch["id"], body.participant_id,
                     participant["team_id"] if participant else None,
                     body.result_date, meters, now))
            else:
                db.execute(
                    "UPDATE daily_results SET manual_distance_m=?, manual_override=1,"
                    " cleared=0, updated_at=? WHERE id=?", (meters, now, row["id"]))
        elif body.action == "clear":
            if row is None:
                participant = db.query_one("SELECT team_id FROM participants WHERE id=?",
                                           (body.participant_id,))
                db.execute(
                    "INSERT INTO daily_results(challenge_id, participant_id, team_id,"
                    " result_date, manual_distance_m, manual_override, cleared,"
                    " updated_at) VALUES(?,?,?,?,?,1,1,?)",
                    (ch["id"], body.participant_id,
                     participant["team_id"] if participant else None,
                     body.result_date, None, now))
            else:
                db.execute(
                    "UPDATE daily_results SET manual_override=1, cleared=1,"
                    " updated_at=? WHERE id=?", (now, row["id"]))
        else:  # reset -> back to automatic value
            if row:
                db.execute(
                    "UPDATE daily_results SET manual_override=0, cleared=0,"
                    " manual_distance_m=NULL, updated_at=? WHERE id=?", (now, row["id"]))
        db.commit()
        db.audit("cell_edit", "daily_result",
                 f"{body.participant_id}:{body.result_date}",
                 old_value=str(old), new_value=body.action,
                 source="admin", reason=body.reason)
        return JSONResponse({"ok": True})

    # ---------------------------------------------------------- participants
    class ParticipantBody(BaseModel):
        id: int | None = None
        telegram_user_id: int | None = None
        display_name: str = ""
        team_id: int | None = None
        status: str | None = None
        apply_scope: str = "all"  # all | future (informational flag)

    @app.get("/admin/api/participants")
    async def api_participants(request: Request):
        _admin_or_401(request)
        db = app.state.db
        rows = db.query(
            "SELECT p.id, p.telegram_user_id, p.telegram_username, p.telegram_name,"
            " p.display_name, p.team_id, t.name AS team_name, p.status,"
            " p.created_at FROM participants p LEFT JOIN teams t ON t.id=p.team_id"
            " WHERE p.challenge_id=? ORDER BY p.id",
            (db.query_one("SELECT id FROM challenges ORDER BY id LIMIT 1")["id"],))
        return JSONResponse([dict(r) for r in rows])

    @app.post("/admin/api/participants")
    async def api_participant_save(request: Request, body: ParticipantBody):
        _admin_or_401(request)
        _csrf_guard(request)
        db = app.state.db
        now = datetime.now(UTC).isoformat()
        ch = db.query_one("SELECT id FROM challenges ORDER BY id LIMIT 1")["id"]
        if body.id:
            old = db.query_one("SELECT * FROM participants WHERE id=?", (body.id,))
            if not old:
                raise HTTPException(status_code=404, detail="участник не найден")
            db.execute(
                "UPDATE participants SET display_name=?, team_id=?, status=?,"
                " updated_at=? WHERE id=?",
                (body.display_name or old["display_name"],
                 body.team_id if body.team_id is not None else old["team_id"],
                 body.status or old["status"], now, body.id))
            db.audit("participant_edit", "participant", body.id,
                     old_value=dict(old) and old["display_name"],
                     new_value=body.display_name,
                     reason=f"scope={body.apply_scope}")
        else:
            if not body.telegram_user_id and not body.display_name:
                raise HTTPException(status_code=400,
                                    detail="укажите Telegram ID или имя")
            db.execute(
                "INSERT INTO participants(challenge_id, telegram_user_id,"
                " display_name, team_id, status, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (ch, body.telegram_user_id, body.display_name, body.team_id,
                 "active", now, now))
            db.audit("participant_created", "participant",
                     db.query_one("SELECT last_insert_rowid()")["last_insert_rowid()"],
                     new_value=body.display_name)
        db.commit()
        return JSONResponse({"ok": True})

    class MergeBody(BaseModel):
        from_id: int
        to_id: int

    @app.post("/admin/api/participants/merge")
    async def api_participant_merge(request: Request, body: MergeBody):
        _admin_or_401(request)
        _csrf_guard(request)
        if body.from_id == body.to_id:
            raise HTTPException(status_code=400, detail="нельзя объединить с собой")
        db = app.state.db
        with db.transaction():
            db.execute(
                "UPDATE telegram_messages SET participant_id=?"
                " WHERE participant_id=?", (body.to_id, body.from_id))
            db.execute("DELETE FROM daily_results WHERE participant_id=?",
                       (body.from_id,))
            db.execute(
                "UPDATE participants SET status='merged', merged_into=? WHERE id=?",
                (body.to_id, body.from_id))
        db.commit()
        db.audit("participant_merge", "participant", body.from_id,
                 new_value=str(body.to_id))
        return JSONResponse({"ok": True})

    # --------------------------------------------------------------- teams
    class TeamBody(BaseModel):
        id: int
        name: str | None = None
        color: str | None = None

    @app.post("/admin/api/teams")
    async def api_team_save(request: Request, body: TeamBody):
        _admin_or_401(request)
        _csrf_guard(request)
        db = app.state.db
        row = db.query_one("SELECT * FROM teams WHERE id=?", (body.id,))
        if not row:
            raise HTTPException(status_code=404, detail="команда не найдена")
        db.execute("UPDATE teams SET name=COALESCE(?, name), color=COALESCE(?, color)"
                   " WHERE id=?", (body.name, body.color, body.id))
        db.commit()
        db.audit("team_edit", "team", body.id, new_value=f"{body.name}/{body.color}")
        return JSONResponse({"ok": True})

    class AliasBody(BaseModel):
        team_id: int
        alias: str

    @app.post("/admin/api/aliases")
    async def api_alias_add(request: Request, body: AliasBody):
        _admin_or_401(request)
        _csrf_guard(request)
        from ..parser import normalize
        norm = normalize(body.alias)
        if not norm:
            raise HTTPException(status_code=400, detail="пустой синоним")
        db = app.state.db
        db.execute("INSERT OR IGNORE INTO team_aliases(team_id, alias) VALUES(?,?)",
                   (body.team_id, norm))
        db.commit()
        db.audit("alias_added", "team", body.team_id, new_value=norm)
        return JSONResponse({"ok": True})

    @app.delete("/admin/api/aliases/{alias_id}")
    async def api_alias_delete(request: Request, alias_id: int):
        _admin_or_401(request)
        if not auth.check_csrf(request):
            raise HTTPException(status_code=403, detail="CSRF-токен недействителен")
        db = app.state.db
        row = db.query_one("SELECT * FROM team_aliases WHERE id=?", (alias_id,))
        db.execute("DELETE FROM team_aliases WHERE id=?", (alias_id,))
        db.commit()
        if row:
            db.audit("alias_removed", "team", row["team_id"], old_value=row["alias"])
        return JSONResponse({"ok": True})

    @app.get("/admin/api/aliases")
    async def api_aliases(request: Request):
        _admin_or_401(request)
        db = app.state.db
        rows = db.query(
            "SELECT a.id, a.team_id, a.alias, t.name AS team_name FROM team_aliases a"
            " JOIN teams t ON t.id=a.team_id ORDER BY t.id, a.alias")
        return JSONResponse([dict(r) for r in rows])

    # --------------------------------------------------------------- errors
    @app.get("/admin/api/unparsed")
    async def api_unparsed(request: Request):
        _admin_or_401(request)
        db = app.state.db
        rows = db.query(
            "SELECT m.id, m.chat_id, m.message_id, m.text, m.sent_at, m.edit_date,"
            " m.parse_status, m.error_text, m.report_date, m.distance_m,"
            " m.participant_id, p.display_name, p.telegram_name"
            " FROM telegram_messages m LEFT JOIN participants p ON p.id=m.participant_id"
            " WHERE m.parse_status IN ('unrecognized','team_conflict','late',"
            " 'suspicious') ORDER BY m.sent_at DESC LIMIT 500")
        out = []
        for r in rows:
            d = dict(r)
            link = (f"https://t.me/c/{abs(r['chat_id'])}/{r['message_id']}"
                    if r["chat_id"] < 0 else
                    f"https://t.me/c/{r['chat_id']}/{r['message_id']}")
            d["tg_link"] = link
            out.append(d)
        return JSONResponse(out)

    class UnparsedFix(BaseModel):
        message_id: int
        action: str = Field(pattern="^(ignore|apply)$")
        participant_id: int | None = None
        result_date: str | None = None
        distance_km: float | None = None

    @app.post("/admin/api/unparsed")
    async def api_unparsed_fix(request: Request, body: UnparsedFix):
        _admin_or_401(request)
        _csrf_guard(request)
        db = app.state.db
        msg = db.query_one("SELECT * FROM telegram_messages WHERE id=?",
                           (body.message_id,))
        if not msg:
            raise HTTPException(status_code=404, detail="сообщение не найдено")
        if body.action == "ignore":
            db.execute("UPDATE telegram_messages SET parse_status='ignored' WHERE id=?",
                       (body.message_id,))
            db.commit()
            db.audit("message_ignored", "telegram_message", body.message_id,
                     old_value=msg["parse_status"], new_value="ignored")
            return JSONResponse({"ok": True})
        # apply manually to the table
        if not (body.participant_id and body.result_date and
                body.distance_km is not None):
            raise HTTPException(status_code=400,
                                detail="укажите участника, дату и дистанцию")
        d = date.fromisoformat(body.result_date)
        ch = db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")
        if not (date.fromisoformat(ch["start_date"]) <= d <=
                date.fromisoformat(ch["end_date"])):
            raise HTTPException(status_code=400, detail="дата вне периода челленджа")
        meters = int(round(body.distance_km * 1000))
        now = datetime.now(UTC).isoformat()
        row = db.query_one(
            "SELECT * FROM daily_results WHERE participant_id=? AND result_date=?",
            (body.participant_id, body.result_date))
        if row:
            db.execute(
                "UPDATE daily_results SET manual_distance_m=?, manual_override=1,"
                " cleared=0, source_message_id=?, updated_at=? WHERE id=?",
                (meters, msg["id"], now, row["id"]))
        else:
            participant = db.query_one("SELECT team_id FROM participants WHERE id=?",
                                       (body.participant_id,))
            db.execute(
                "INSERT INTO daily_results(challenge_id, participant_id, team_id,"
                " result_date, manual_distance_m, manual_override, source_message_id,"
                " cleared, updated_at) VALUES(?,?,?,?,?,1,?,0,?)",
                (ch["id"], body.participant_id,
                 participant["team_id"] if participant else None,
                 body.result_date, meters, msg["id"], now))
        db.execute(
            "UPDATE telegram_messages SET parse_status='ok', error_text=?,"
            " participant_id=COALESCE(?, participant_id), report_date=?,"
            " distance_m=? WHERE id=?",
            (f"исправлено вручную администратором",
             body.participant_id, body.result_date, meters, msg["id"]))
        db.commit()
        db.audit("unparsed_applied", "telegram_message", msg["id"],
                 new_value=f"{body.participant_id}/{body.result_date}/{meters}м")
        # recompute the affected cell (auto value now includes this message)
        svc = SyncService(db, app.state.settings)
        svc.recompute_result(body.participant_id, body.result_date)
        return JSONResponse({"ok": True})

    # ------------------------------------------------------------ day close
    class DayBody(BaseModel):
        day: str
        force: bool = False

    @app.post("/admin/api/day")
    async def api_day(request: Request, body: DayBody):
        _admin_or_401(request)
        _csrf_guard(request)
        db = app.state.db
        svc = SyncService(db, app.state.settings)
        d = date.fromisoformat(body.day)
        if body.force:
            db.execute(
                "UPDATE challenge_days SET status='open', needs_review=0,"
                " closed_at=NULL WHERE challenge_id=? AND day_date=?",
                (svc.ch["id"], body.day))
            db.commit()
            db.audit("day_reopened", "challenge_day", body.day, source="admin")
            return JSONResponse({"ok": True, "status": "open"})
        svc.close_day(d)
        return JSONResponse({"ok": True, "status": "closed"})

    # ----------------------------------------------------------------- logs
    @app.get("/admin/api/logs")
    async def api_logs(request: Request):
        _admin_or_401(request)
        db = app.state.db
        sync = db.query(
            "SELECT * FROM sync_logs ORDER BY id DESC LIMIT 100")
        audit = db.query("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 200")
        return JSONResponse({
            "sync": [dict(r) for r in sync],
            "audit": [dict(r) for r in audit]})

    # ------------------------------------------------------------- status
    @app.get("/admin/api/status")
    async def api_status(request: Request):
        _admin_or_401(request)
        db = app.state.db
        s = app.state.settings
        worker = app.state.worker
        last_ok = db.query_one(
            "SELECT * FROM sync_logs WHERE status IN ('success','partial') "
            "ORDER BY id DESC LIMIT 1")
        next_sync = None
        if last_ok and not s.is_demo and s.telegram_configured:
            last_dt = datetime.fromisoformat(last_ok["finished_at"])
            next_sync = (last_dt + timedelta(seconds=s.sync_interval_seconds)).isoformat()
        db_size = db.path
        import os
        size = os.path.getsize(db_size) if os.path.exists(db_size) else 0
        counts = {
            "participants": db.query_one(
                "SELECT COUNT(*) c FROM participants WHERE status='active'")["c"],
            "messages": db.query_one("SELECT COUNT(*) c FROM telegram_messages")["c"],
            "unparsed": db.query_one(
                "SELECT COUNT(*) c FROM telegram_messages WHERE parse_status IN"
                " ('unrecognized','team_conflict','late','suspicious')")["c"],
        }
        return JSONResponse({
            "demo": s.is_demo,
            "telegram_configured": s.telegram_configured,
            "connected": worker.connected if worker else None,
            "worker_error": worker.last_error if worker else None,
            "paused": db.get_setting("sync_paused", "0") == "1",
            "last_sync_at": last_ok["finished_at"] if last_ok else None,
            "next_sync_at": next_sync,
            "counts": counts,
            "db_size": size,
            "version": APP_VERSION,
        })

    class PauseBody(BaseModel):
        paused: bool

    @app.post("/admin/api/pause")
    async def api_pause(request: Request, body: PauseBody):
        _admin_or_401(request)
        _csrf_guard(request)
        app.state.db.set_setting("sync_paused", "1" if body.paused else "0")
        return JSONResponse({"ok": True, "paused": body.paused})