"""Demo mode: seed a self-contained demo database (no Telegram needed)."""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def seed_demo_data(state) -> None:
    """Populate the demo db with a few weeks of plausible results."""
    db = state.db
    s = state.settings
    if db.query_one("SELECT id FROM participants LIMIT 1"):
        return  # already seeded

    ch = db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")
    random.seed(42)
    # demo period: 14 декабря — 12 января (включительно), привязан к текущему году
    today = datetime.now(ZoneInfo(s.challenge_tz)).date()
    start = today.replace(month=12, day=14)
    if start > today:
        start = start.replace(year=start.year - 1)
    end = date(start.year, 12, 31) + timedelta(days=12)  # 12 января
    last_data_day = min(end, today)

    # demo admin so the panel can be explored without Telegram
    from .auth import create_admin
    create_admin(db, "admin", "demo12345")

    # re-point challenge to demo period
    db.execute("UPDATE challenges SET start_date=?, end_date=? WHERE id=?",
               (start.isoformat(), end.isoformat(), ch["id"]))

    teams = {r["name"]: r["id"] for r in db.query(
        "SELECT id, name FROM teams WHERE challenge_id=?", (ch["id"],))}
    yellow, black = teams["Жёлтые"], teams["Чёрные"]

    names = [
        ("Александр", yellow), ("Никита", yellow), ("Дмитрий", yellow),
        ("Сергей", yellow), ("Максим", yellow), ("Иван", yellow),
        ("Павел", yellow), ("Артур", yellow), ("Егор", yellow),
        ("Роман", yellow), ("Андрей", black), ("Михаил", black),
        ("Кирилл", black), ("Виктор", black), ("Олег", black),
        ("Денис", black), ("Тимур", black), ("Глеб", black),
        ("Владислав", black), ("Пётр", black),
    ]
    day = start
    msg_id = 1000
    month_names = {12: "декабря", 1: "января"}
    while day <= last_data_day:
        for i, (name, team_id) in enumerate(names):
            # several empty cells; a zero report; varied distances
            r = random.random()
            if r < 0.15:
                day += timedelta(days=0)
                continue  # no report this day
            if r < 0.18:
                distance = "0"
            else:
                distance = f"{random.uniform(3, 12):.2f}".replace(".", ",")
            uname = f"user{i}_{day.day}"
            sent = datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo(s.challenge_tz)) \
                + timedelta(hours=random.randint(7, 22))
            # find or create participant
            p = db.query_one(
                "SELECT id FROM participants WHERE challenge_id=? AND telegram_name=?",
                (ch["id"], name))
            if p is None:
                cur = db.execute(
                    "INSERT INTO participants(challenge_id, telegram_user_id,"
                    " telegram_username, telegram_name, display_name, team_id,"
                    " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (ch["id"], 100000 + i, uname, name, name, team_id,
                     "active", sent.isoformat(), sent.isoformat()))
                pid = cur.lastrowid
            else:
                pid = p["id"]
            msg_id += 1
            db.execute(
                "INSERT INTO telegram_messages(challenge_id, chat_id, message_id,"
                " participant_id, text, team_name_raw, team_id, report_date,"
                " day_number, distance_m, sent_at, last_checked_at, deleted,"
                " parse_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ch["id"], -1001234567890, msg_id, pid,
                 f"Команда {'Жёлтые' if team_id == yellow else 'Чёрные'}\n"
                 f"День {(day - start).days + 1}, {day.day} {month_names[day.month]}\n"
                 f"Итого: {distance} км",
                 "", team_id, day.isoformat(), (day - start).days + 1,
                 int(float(distance.replace(".", ",").replace(",", ".")) * 1000),
                 sent.isoformat(), sent.isoformat(), 0, "ok"))
            db.execute(
                "INSERT INTO daily_results(challenge_id, participant_id, team_id,"
                " result_date, auto_distance_m, source_message_id, updated_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (ch["id"], pid, team_id, day.isoformat(),
                 int(float(distance.replace(",", ".")) * 1000), msg_id,
                 sent.isoformat()))
        day += timedelta(days=1)

    # a couple of manual corrections and one cleared cell
    db.execute("UPDATE daily_results SET manual_distance_m=7000, manual_override=1"
               " WHERE participant_id=(SELECT id FROM participants WHERE telegram_name='Александр')"
               " AND result_date=?", (start.isoformat(),))
    db.execute("UPDATE daily_results SET manual_override=1, cleared=1"
               " WHERE participant_id=(SELECT id FROM participants WHERE telegram_name='Никита')"
               " AND result_date=?", ((start + timedelta(days=1)).isoformat(),))

    # one unrecognized message for the errors page
    err_day = (start + timedelta(days=1))
    err_ts = datetime.combine(err_day, datetime.min.time(), tzinfo=ZoneInfo(s.challenge_tz)).isoformat()
    db.execute(
        "INSERT INTO telegram_messages(challenge_id, chat_id, message_id, text,"
        " sent_at, last_checked_at, deleted, parse_status, error_text)"
        " VALUES(?,?,?,?,?,?,0,'unrecognized','название команды не распознано или неоднозначно')",
        (ch["id"], -1001234567890, 999999,
         f"Команда Капитан\nДень 2, {err_day.day} {month_names[err_day.month]}\nИтого: 5 км",
         err_ts, err_ts))

    db.commit()