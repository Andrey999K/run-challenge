"""FastAPI application: routes, templates, scheduler startup."""
from __future__ import annotations

import io
import logging
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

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


@app.get("/api/export.xlsx")
async def export_xlsx():
    """Excel-выгрузка в формате книги «Мотивейтед Бег»: статистика по участникам
    и командам (формулы SUM), список участников и расстановка по командам."""
    stats = build_stats(app.state.db, app.state.settings.challenge_tz)
    if not stats.get("configured"):
        return JSONResponse({"error": "челлендж не настроен"}, status_code=400)

    days = stats["days"]
    day_labels = [d[8:10] + "/" + d[5:7] for d in days]  # дд/мм
    last_letter = get_column_letter(3 + len(days))  # день 1 — колонка D
    teams = stats["teams"]
    team_rank = {t["id"]: i for i, t in enumerate(teams)}
    parts = stats["participants"]

    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="2B2B31")
    header_font = Font(bold=True, color="FFFFFF")
    thin = Alignment(horizontal="left")

    def style_header(sheet, ncols=None):
        ncols = ncols or sheet.max_column
        for j in range(1, ncols + 1):
            c = sheet.cell(1, j)
            c.fill = header_fill
            c.font = header_font
            c.alignment = thin
        sheet.freeze_panes = "A2"

    def team_style(t):
        """Фон/шрифт строки под цвет команды: жёлтые — светлые, чёрные — тёмные."""
        n = (t or "").lower()
        if n.startswith("ч") or "black" in n:
            return PatternFill("solid", fgColor="434343"), Font(color="FFFFFF")
        return PatternFill("solid", fgColor="FFF2CC"), None

    # --- лист 1: статистика по участникам ---
    ws = wb.active
    ws.title = "Статистика по участникам"
    ws.append(["Участник", "Команда", "Общая дистанция"] + day_labels)
    by_team = sorted(parts, key=lambda r: (team_rank.get(r["team_id"], 99),
                                           -(r["total"] or 0)))
    for i, r in enumerate(by_team, start=2):
        ws.append([r["name"], r["team"],
                   f"=SUM(D{i}:{last_letter}{i})"] +
                  [r["days"].get(d) if r["days"].get(d) is not None else None
                   for d in days])
        fill, font = team_style(r["team"])
        for j in range(1, 4 + len(days)):
            c = ws.cell(i, j)
            c.fill = fill
            if font:
                c.font = font
        ws.cell(i, 1).font = Font(bold=True, color=font.color.rgb if font else "1C1E21")
        for j in range(3, 4 + len(days)):
            ws.cell(i, j).number_format = "0.00"
    style_header(ws)
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 20
    ws.column_dimensions["C"].width = 16
    for j in range(4, 4 + len(days)):
        ws.column_dimensions[get_column_letter(j)].width = 9

    # --- лист 2: статистика по командам ---
    ws2 = wb.create_sheet("Статистика по командам")
    ws2.append(["Команда", "Общая дистанция", "Разница в дистанции"] + day_labels)
    n = len(teams)
    for i, t in enumerate(teams, start=2):
        members = [r for r in parts if r["team_id"] == t["id"]]
        row = [t["name"], f"=SUM(D{i}:{last_letter}{i})"]
        if n == 2:  # как в образце: живая формула сравнения двух команд
            a, b = 2, 3
            t1, t2 = teams[0]["name"], teams[1]["name"]
            row.append(f'=IF(B{a}>B{b},"{t1} +"&(B{a}-B{b})&" км",'
                       f'IF(B{b}>B{a},"{t2} +"&(B{b}-B{a})&" км","Ничья"))')
        else:
            lead = max(teams, key=lambda x: x["total_km"])
            diff = t["total_km"] - lead["total_km"]
            row.append("лидер" if diff == 0 else f"{diff:+.2f} км от лидера")
        ws2.append(row)
        fill, font = team_style(t["name"])
        for j in range(1, 4 + len(days)):
            c = ws2.cell(i, j)
            c.fill = fill
            if font:
                c.font = font
        ws2.cell(i, 1).font = Font(bold=True, color=font.color.rgb if font else "1C1E21")
        for j in range(2, 4 + len(days)):
            ws2.cell(i, j).number_format = "0.00"
        for j, d in enumerate(days):
            vals = [r["days"].get(d) for r in members
                    if r["days"].get(d) is not None]
            ws2.cell(row=i, column=4 + j, value=sum(vals) if vals else None)
    style_header(ws2)
    ws2.column_dimensions["A"].width = 20
    ws2.column_dimensions["B"].width = 16
    ws2.column_dimensions["C"].width = 28
    for j in range(4, 4 + len(days)):
        ws2.column_dimensions[get_column_letter(j)].width = 9

    # --- лист 3: список участников ---
    ws3 = wb.create_sheet("Список участников")
    ws3.append(["Участник", "Уровень", _km_header(len(days)), "Команда", "Роль"])
    for r in sorted(parts, key=lambda r: -(r["total"] or 0)):
        ws3.append([r["name"], None, r["total"] if r["total"] is not None else 0,
                    r["team"], None])
        ws3.cell(ws3.max_row, 3).number_format = "0.00"
    style_header(ws3)
    for col, w in (("A", 26), ("B", 14), ("C", 22), ("D", 20), ("E", 14)):
        ws3.column_dimensions[col].width = w

    # --- лист 4: расстановка по командам ---
    ws4 = wb.create_sheet("Команды")
    cols = []
    for t in teams:
        cols.append([t["name"]] +
                    [r["name"] for r in sorted(
                        (r for r in parts if r["team_id"] == t["id"]),
                        key=lambda r: -(r["total"] or 0))])
    depth = max(len(c) for c in cols)
    for i in range(depth):
        ws4.append([c[i] if i < len(c) else None for c in cols])
    style_header(ws4, ncols=len(teams))
    for k, t in enumerate(teams, start=1):
        fill, _ = team_style(t["name"])
        n = t["name"].lower()
        light = not (n.startswith("ч") or "black" in n)
        c = ws4.cell(1, k)
        c.fill = fill
        c.font = Font(bold=True, color="1C1E21" if light else "FFFFFF")
        for i in range(1, depth):
            ws4.cell(i + 1, k).font = Font(bold=True, color="1C1E21")
        ws4.column_dimensions[get_column_letter(k)].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    return Response(
        buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument"
                   ".spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=challenge.xlsx"})


def _km_header(n_days: int) -> str:
    if n_days % 10 == 1 and n_days % 100 != 11:
        form = "день"
    elif n_days % 10 in (2, 3, 4) and n_days % 100 not in (12, 13, 14):
        form = "дня"
    else:
        form = "дней"
    return f"Дистанция за {n_days} {form}"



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