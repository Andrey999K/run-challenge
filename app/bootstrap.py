"""Bootstrap helpers: create app state (db, services, challenge seed)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from .config import Settings, settings
from .database import Database


DEFAULT_TEAMS = [
    # (display name, color, aliases)
    ("Жёлтые", "#f2c200", [
        "желтые", "жёлтых", "желтых", "команда желтых", "команда желтые",
        "желтая команда", "желтые команда", "желтенькие", "желт",
        "yellow", "желтый", "желтые команда",
    ]),
    ("Чёрные", "#2b2b31", [
        "черные", "чёрных", "черных", "команда черных", "команда черные",
        "черная команда", "черные команда", "черненькие", "черн",
        "черный", "афроамериканцы", "black",
    ]),
]


@dataclass
class AppState:
    settings: Settings
    db: Database


def build_app_state(s: Settings | None = None) -> AppState:
    """Create (or open) the database and make sure the challenge + teams exist."""
    s = s or settings
    path = s.demo_database_path if s.is_demo else s.database_path
    db = Database(path)
    ensure_challenge(db, s)
    return AppState(settings=s, db=db)


def ensure_challenge(db: Database, s: Settings) -> int:
    """Insert the challenge row and two teams on first run; return challenge id."""
    ch = db.query_one("SELECT id, start_date, end_date FROM challenges ORDER BY id LIMIT 1")
    if ch:
        # dates are env-controlled: keep the row in sync with settings
        if s.challenge_start or s.challenge_end:
            db.execute(
                "UPDATE challenges SET start_date=?, end_date=? WHERE id=?",
                (s.challenge_start or ch["start_date"],
                 s.challenge_end or ch["end_date"], ch["id"]))
            db.commit()
        return ch["id"]
    start = s.challenge_start or date.today().isoformat()
    end = s.challenge_end or (date.today().isoformat())
    with db.transaction():
        cur = db.execute(
            "INSERT INTO challenges(name, start_date, end_date, timezone, settings,"
            " status) VALUES(?,?,?,?,?,?)",
            (s.challenge_name, start, end, s.challenge_tz,
             f'{{"day_cutoff": "{s.day_cutoff}", "max_distance_km": '
             f'{s.max_report_distance_km}, "sync_interval": {s.sync_interval_seconds}}}',
             "active"))
        cid = cur.lastrowid
        for name, color, aliases in DEFAULT_TEAMS:
            tcur = db.execute(
                "INSERT INTO teams(challenge_id, name, color) VALUES(?,?,?)",
                (cid, name, color))
            tid = tcur.lastrowid
            for alias in aliases:
                db.execute(
                    "INSERT OR IGNORE INTO team_aliases(team_id, alias) VALUES(?,?)",
                    (tid, alias))
    db.commit()
    return db.query_one("SELECT id FROM challenges ORDER BY id LIMIT 1")["id"]


def challenge_days(ctx) -> list[date]:
    """All challenge dates from start to end inclusive."""
    days = []
    d = ctx.start_date
    from datetime import timedelta
    while d <= ctx.end_date:
        days.append(d)
        d += timedelta(days=1)
    return days