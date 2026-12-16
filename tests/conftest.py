"""Shared fixtures: temp database, teams, challenge context, fake messages."""
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.bootstrap import DEFAULT_TEAMS, ensure_challenge  # noqa: E402
from app.config import Settings  # noqa: E402
from app.database import Database  # noqa: E402
from app.parser import ChallengeContext, normalize  # noqa: E402
from app.sync_service import SyncService  # noqa: E402

UTC = timezone.utc
TZ = ZoneInfo("Europe/Moscow")
START = date(2024, 12, 14)


def make_settings(tmp_path) -> Settings:
    s = Settings()
    s.secret_key = "test-secret"
    s.challenge_start = START.isoformat()
    s.challenge_end = date(2025, 1, 11).isoformat()
    s.challenge_tz = "Europe/Moscow"
    s.database_path = tmp_path / "test.db"
    s.demo_mode = False
    return s


@pytest.fixture
def env(tmp_path):
    s = make_settings(tmp_path)
    db = Database(s.database_path)
    cid = ensure_challenge(db, s)
    teams = {r["name"]: r["id"] for r in db.query(
        "SELECT id, name FROM teams WHERE challenge_id=?", (cid,))}
    svc = SyncService(db, s)
    aliases = {teams[name]: [normalize(a) for a in als]
               for name, _color, als in DEFAULT_TEAMS}
    ctx = ChallengeContext(
        start_date=START, end_date=date(2025, 1, 11), tz=TZ,
        max_distance_m=100_000, team_aliases=aliases)

    def msg(text, sender_id=1, name="Тест", mid=100, sent_hour=12,
            day=None, edit=False):
        d = day or START
        sent = datetime.combine(d, datetime.min.time(), tzinfo=TZ) + \
            timedelta(hours=sent_hour)
        return {
            "message_id": mid, "sent_at": sent.astimezone(UTC).isoformat(),
            "edit_date": sent.astimezone(UTC).isoformat() if edit else None,
            "sender_id": sender_id, "sender_name": name,
            "username": "tester", "text": text,
        }

    return {"settings": s, "db": db, "svc": svc, "ctx": ctx,
            "teams": teams, "msg": msg, "cid": cid}


def cell(env, pid, day):
    return env["db"].query_one(
        "SELECT * FROM daily_results WHERE participant_id=? AND result_date=?",
        (pid, day.isoformat()))


def participant(env, tg_id=1):
    return env["db"].query_one(
        "SELECT * FROM participants WHERE telegram_user_id=?", (tg_id,))


REPORT = "Команда Жёлтые\nДень 1, 14 декабря\nИтого: 5.15 км"