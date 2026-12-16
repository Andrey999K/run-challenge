"""FastAPI application: routes, templates, scheduler startup."""
from __future__ import annotations

import csv
import io
import logging
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .auth import require_admin, current_admin_id
from .bootstrap import build_app_state
from .config import APP_VERSION, settings
from .statistics import build_stats

logging.basicConfig(level=getattr(logging, settings.log_level, logging.INFO))
log = logging.getLogger("running-challenge")

app = FastAPI(title="Running Challenge", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")


@app.on_event("startup")
def _startup():
    # DEMO_MODE can arrive as an env var after config import (tests/scripts)
    import os
    if os.environ.get("DEMO_MODE", "").strip().lower() in ("1", "true", "yes", "on"):
        settings.demo_mode = True
    state = build_app_state(settings)
    app.state.settings = settings
    app.state.db = state.db
    app.state.worker = None
    if settings.is_demo:
        from .demo import seed_demo_data
        seed_demo_data(state)
        log.info("demo mode: seeded demo database at %s", settings.demo_database_path)
    elif settings.telegram_configured:
        from .telegram_client import TelegramWorker
        worker = TelegramWorker(state, settings)
        worker.start()
        app.state.worker = worker
        log.info("telegram worker started")
    else:
        log.warning("telegram is not configured; run scripts/telegram_login.py "
                    "and fill .env (API_ID, API_HASH, PHONE, FORUM IDs)")


@app.on_event("shutdown")
def _shutdown():
    if app.state.worker:
        app.state.worker.shutdown()


# ------------------------------------------------------------------ public
@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {
        "request": request, "version": APP_VERSION, "demo": settings.is_demo})


@app.get("/api/stats")
async def api_stats():
    stats = build_stats(app.state.db, app.state.settings.challenge_tz)
    # strip anything personal: only display names are present by construction
    return JSONResponse(stats)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'>"
        "<text x='2' y='26' font-size='26'>🏃</text></svg>",
        media_type="image/svg+xml")


@app.get("/api/export.csv")
async def export_csv():
    stats = build_stats(app.state.db, app.state.settings.challenge_tz)
    if not stats.get("configured"):
        return JSONResponse({"error": "челлендж не настроен"}, status_code=400)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    header = ["Участник", "Команда", "Всего"] + stats["days"]
    w.writerow(header)
    for r in stats["participants"]:
        w.writerow([r["name"], r["team"],
                    r["total"] if r["total"] is not None else ""] +
                   [r["days"].get(d, "") if r["days"].get(d) is not None else ""
                    for d in stats["days"]])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=challenge.csv"})


# -------------------------------------------------------------------- admin
from .routes import admin as admin_routes  # noqa: E402

admin_routes.register(app)


@app.get("/admin/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if current_admin_id(request):
        return HTMLResponse("<script>location='/admin';</script>")
    resp = templates.TemplateResponse(request, "login.html", {
        "request": request, "error": None})
    from .auth import ensure_csrf_cookie
    ensure_csrf_cookie(request, resp)
    return resp