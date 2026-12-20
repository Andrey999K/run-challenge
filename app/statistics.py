"""Statistics computation for the public page and the admin dashboard.

Reads only from SQLite. Distances are integer meters internally; the API
returns kilometers as floats rounded for display.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .database import Database

UTC = timezone.utc


def meters_to_km(m: int | None) -> float | None:
    return None if m is None else round(m / 1000, 3)


def effective_distance(row) -> int | None:
    """Manual override wins; cleared cell is empty; otherwise auto value."""
    if row["manual_override"]:
        return None if row["cleared"] else row["manual_distance_m"]
    return row["auto_distance_m"]


def get_context_days(db: Database):
    ch = db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")
    if not ch:
        return None
    days = []
    d = date.fromisoformat(ch["start_date"])
    end = date.fromisoformat(ch["end_date"])
    while d <= end:
        days.append(d)
        d += timedelta(days=1)
    return ch, days


def build_stats(db: Database, tz_name: str = "Europe/Moscow") -> dict:
    """Full stats payload for the public table and team summary cards."""
    info = get_context_days(db)
    if info is None:
        return {"configured": False}
    ch, days = info
    tz = ZoneInfo(tz_name or ch["timezone"])
    now_local = datetime.now(tz)

    teams = db.query(
        "SELECT id, name, color FROM teams WHERE challenge_id=? ORDER BY id",
        (ch["id"],))
    participants = db.query(
        "SELECT p.*, t.name AS team_name, t.color AS team_color "
        "FROM participants p LEFT JOIN teams t ON t.id = p.team_id "
        "WHERE p.challenge_id=? AND p.status IN ('active','hidden') "
        "ORDER BY p.display_name, p.id",
        (ch["id"],))

    results = db.query(
        "SELECT * FROM daily_results WHERE challenge_id=?", (ch["id"],))
    res_map: dict[tuple[int, str], dict] = {
        (r["participant_id"], r["result_date"]): r for r in results}

    today = now_local.date()
    rows = []
    for p in participants:
        cells = {}
        total = 0
        has_total = False
        for d in days:
            row = res_map.get((p["id"], d.isoformat()))
            if row is None:
                cells[d.isoformat()] = None
                continue
            v = effective_distance(row)
            cells[d.isoformat()] = meters_to_km(v)
            if v is not None:
                total += v
                has_total = True
        display = p["display_name"] or p["telegram_name"] or \
            (p["telegram_username"] or f"участник {p['telegram_user_id'] or p['id']}")
        if p["telegram_username"]:
            tg_link = "https://t.me/" + p["telegram_username"]
        elif p["telegram_user_id"]:
            tg_link = f"tg://user?id={p['telegram_user_id']}"
        else:
            tg_link = ""
        rows.append({
            "id": p["id"],
            "name": display,
            "tg_link": tg_link,
            "team": p["team_name"] or "—",
            "team_id": p["team_id"],
            "team_color": p["team_color"] or "#888888",
            "total": round(total / 1000, 2) if has_total else None,
            "days": cells,
            "manual_dates": sorted(
                d for (pid, d), r in res_map.items()
                if pid == p["id"] and r["manual_override"]),
        })

    # team summary
    team_stats = []
    for t in teams:
        members = [r for r in rows if r["team_id"] == t["id"]]
        total_m = sum(
            (r["total"] or 0) * 1000 for r in members)
        today_key = today.isoformat()
        today_m = sum(
            (r["days"].get(today_key) or 0) * 1000 for r in members)
        reported_today = sum(
            1 for r in members if r["days"].get(today_key) is not None)
        team_stats.append({
            "id": t["id"],
            "name": t["name"],
            "color": t["color"],
            "total_km": round(total_m / 1000, 2),
            "today_km": round(today_m / 1000, 2),
            "members": len(members),
            "reported_today": reported_today,
            "avg_km": round(total_m / 1000 / len(members), 2) if members else 0,
        })
    team_stats.sort(key=lambda x: -x["total_km"])
    for i, t in enumerate(team_stats, 1):
        t["rank"] = i
    leader = team_stats[0] if team_stats else None
    second = team_stats[1] if len(team_stats) > 1 else None
    diff = round(abs((leader["total_km"] if leader else 0) -
                     (second["total_km"] if second else 0)), 2) if leader and second else 0

    last_sync = db.query_one(
        "SELECT finished_at FROM sync_logs WHERE status IN ('success','partial') "
        "ORDER BY finished_at DESC LIMIT 1")
    last_sync_at = last_sync["finished_at"] if last_sync else None
    # Во время старта воркер ещё не успел синхронизироваться, и последний
    # успешный синк мог быть давно (из прошлой сессии). Свежий boot считаем
    # актуальными данными: иначе первый заход после перезапуска показывал
    # предупреждение, которое пропадало через секунду.
    boot_at = db.get_setting("telegram_worker_boot_at")
    if boot_at and (last_sync_at is None or boot_at > last_sync_at):
        last_sync_at = boot_at

    # дни, оставшиеся до конца челленджа включительно (сегодня считается)
    days_left = sum(1 for d in days if d >= today)
    current_day = today if ch["start_date"] <= str(today) <= ch["end_date"] else None

    return {
        "configured": True,
        "challenge": {
            "name": ch["name"],
            "start": ch["start_date"],
            "end": ch["end_date"],
        },
        "days": [d.isoformat() for d in days],
        "today": today.isoformat() if ch["start_date"] <= str(today) <= ch["end_date"] else None,
        "days_left": days_left,
        "leader": leader["name"] if leader else None,
        "diff_km": diff,
        "teams": team_stats,
        "participants": rows,
        "generated_at": datetime.now(UTC).isoformat(),
        "last_sync_at": last_sync_at,
    }