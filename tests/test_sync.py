"""Sync scenarios: edits, deletions, resends, manual overrides, closed days,
partial syncs, statistics."""
from datetime import date, timedelta

from conftest import REPORT, START, cell, participant


def _sync(env, msgs, **kw):
    return env["svc"].sync(msgs, **kw)


def test_correct_report_stored(env):
    _sync(env, [env["msg"](REPORT)])
    p = participant(env)
    c = cell(env, p["id"], START)
    assert c["auto_distance_m"] == 5150
    assert c["manual_override"] == 0


def test_edit_replaces_not_adds(env):
    m = env["msg"](REPORT, mid=1)
    _sync(env, [m])
    p = participant(env)
    edited = dict(m, text=REPORT.replace("5.15", "7"), mid=1)
    _sync(env, [edited])
    assert cell(env, p["id"], START)["auto_distance_m"] == 7000


def test_delete_excludes_result(env):
    _sync(env, [env["msg"](REPORT, mid=1)])
    p = participant(env)
    # authoritative snapshot without the message -> deletion detected
    _sync(env, [], authoritative=True)
    c = cell(env, p["id"], START)
    assert c is None or c["auto_distance_m"] is None
    row = env["db"].query_one(
        "SELECT deleted FROM telegram_messages WHERE message_id=1")
    assert row["deleted"] == 1


def test_delete_without_authority_keeps_result(env):
    _sync(env, [env["msg"](REPORT, mid=1)])
    p = participant(env)
    _sync(env, [], authoritative=False)
    assert cell(env, p["id"], START)["auto_distance_m"] == 5150


def test_resend_uses_last(env):
    _sync(env, [env["msg"](REPORT, mid=1)])
    _sync(env, [env["msg"](REPORT.replace("5.15", "8"), mid=2)])
    p = participant(env)
    assert cell(env, p["id"], START)["auto_distance_m"] == 8000


def test_multiple_reports_same_day_last_wins_and_restore_on_delete(env):
    _sync(env, [env["msg"](REPORT.replace("5.15", "5"), mid=1),
                env["msg"](REPORT.replace("5.15", "8"), mid=2)])
    p = participant(env)
    assert cell(env, p["id"], START)["auto_distance_m"] == 8000
    # delete the last message -> previous report is restored (day open)
    _sync(env, [env["msg"](REPORT.replace("5.15", "5"), mid=1)],
          authoritative=True)
    assert cell(env, p["id"], START)["auto_distance_m"] == 5000


def test_several_participants(env):
    _sync(env, [env["msg"](REPORT, sender_id=1, mid=1),
                env["msg"](REPORT.replace("Жёлтые", "Чёрные")
                           .replace("5.15", "3"), sender_id=2, mid=2,
                           name="Андрей")])
    assert env["db"].query_one(
        "SELECT COUNT(*) c FROM participants WHERE status='active'")["c"] == 2


def test_resync_without_duplication(env):
    m = env["msg"](REPORT)
    _sync(env, [m])
    _sync(env, [m])
    _sync(env, [m])
    assert env["db"].query_one(
        "SELECT COUNT(*) c FROM telegram_messages")["c"] == 1
    assert env["db"].query_one(
        "SELECT COUNT(*) c FROM daily_results")["c"] == 1


def test_repeated_previous_day_heading_is_corrected(env):
    day5 = START + timedelta(days=4)
    day6 = day5 + timedelta(days=1)
    heading = "Черные 🖤\nДень 5, 18 декабря\n"
    previous = env["msg"](heading + "Сегодня: 12.5км\nВсего: 195.8км",
                          mid=1, day=day5)
    report = env["msg"](heading + "Сегодня: 22.7км\nВсего: 218.5км\n\n"
                        "https://strava.app.link/Leb43wpo08b\n\nвосстановительная",
                        mid=2, day=day6, sent_hour=23.5)
    # Telegram returns reports in reverse chronological order.
    _sync(env, [report, previous])
    p = participant(env)
    assert cell(env, p["id"], day5)["auto_distance_m"] == 12500
    assert cell(env, p["id"], day6)["auto_distance_m"] == 22700
    row = env["db"].query_one("SELECT * FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "ok"
    assert row["day_number"] == 6
    assert row["report_date"] == day6.isoformat()
    assert row["text"] == report["text"]

    _sync(env, [report, previous])
    assert cell(env, p["id"], day6)["auto_distance_m"] == 22700
    assert env["db"].query_one(
        "SELECT COUNT(*) c FROM audit_logs WHERE action='report_date_corrected'")["c"] == 1


def test_late_report_without_own_previous_report_still_requires_review(env):
    _sync(env, [env["msg"](REPORT, sender_id=2, mid=1),
                env["msg"](REPORT.replace("5.15", "8"), mid=2,
                           day=START + timedelta(days=1))])
    row = env["db"].query_one("SELECT * FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "late"
    assert cell(env, participant(env)["id"], START + timedelta(days=1)) is None


def test_previously_rejected_report_is_corrected_on_resync(env):
    next_day = START + timedelta(days=1)
    report = env["msg"](REPORT.replace("5.15", "8"), mid=2, day=next_day)
    _sync(env, [report])
    assert env["db"].query_one(
        "SELECT parse_status FROM telegram_messages WHERE message_id=2")["parse_status"] == "late"

    _sync(env, [env["msg"](REPORT, mid=1)])
    _sync(env, [report])
    p = participant(env)
    assert cell(env, p["id"], START)["auto_distance_m"] == 5150
    assert cell(env, p["id"], next_day)["auto_distance_m"] == 8000


def test_deleted_previous_report_cannot_justify_date_correction(env):
    _sync(env, [env["msg"](REPORT, mid=1)])
    next_day = START + timedelta(days=1)
    _sync(env, [env["msg"](REPORT.replace("5.15", "8"), mid=2, day=next_day)],
          authoritative=True)
    row = env["db"].query_one("SELECT * FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "late"
    assert cell(env, participant(env)["id"], next_day) is None


def test_repeated_heading_does_not_correct_reports_two_days_late(env):
    _sync(env, [env["msg"](REPORT, mid=1),
                env["msg"](REPORT.replace("5.15", "8"), mid=2,
                           day=START + timedelta(days=2))])
    row = env["db"].query_one("SELECT * FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "late"


def test_identical_resend_on_next_day_still_requires_review(env):
    _sync(env, [env["msg"](REPORT, mid=1),
                env["msg"](REPORT, mid=2, day=START + timedelta(days=1))])
    row = env["db"].query_one("SELECT * FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "late"


def test_repeated_heading_preserves_reporting_cutoff(env):
    env["settings"].day_cutoff = "02:00"
    _sync(env, [env["msg"](REPORT, mid=1),
                env["msg"](REPORT.replace("5.15", "8"), mid=2,
                           day=START + timedelta(days=1), sent_hour=1),
                env["msg"](REPORT.replace("5.15", "12"), mid=3,
                           day=START + timedelta(days=2), sent_hour=1)])
    p = participant(env)
    assert cell(env, p["id"], START)["auto_distance_m"] == 8000
    assert cell(env, p["id"], START + timedelta(days=1))["auto_distance_m"] == 12000


def test_repeated_heading_does_not_bypass_other_validation(env):
    _sync(env, [env["msg"](REPORT, mid=1),
                env["msg"](REPORT.replace("5.15", "250"), mid=2,
                           day=START + timedelta(days=1)),
                env["msg"](REPORT.replace("Жёлтые", "Чёрные"), mid=3,
                           day=START + timedelta(days=1))])
    assert all(r["parse_status"] != "ok" for r in env["db"].query(
        "SELECT parse_status FROM telegram_messages WHERE message_id IN (2,3)"))
    c = cell(env, participant(env)["id"], START + timedelta(days=1))
    assert c is None or c["auto_distance_m"] is None


def test_distance_change_without_status_change_recomputes(env):
    # парсер улучшили: тот же текст теперь даёт другую дистанцию,
    # статус остался 'ok' — дневной результат всё равно должен обновиться
    m = env["msg"](REPORT)
    _sync(env, [m])
    p = participant(env)
    with env["db"].transaction():
        env["db"].execute(
            "UPDATE telegram_messages SET distance_m=17000 WHERE message_id=100")
        env["db"].execute(
            "UPDATE daily_results SET auto_distance_m=17000 WHERE participant_id=?",
            (p["id"],))
    _sync(env, [m])
    assert cell(env, p["id"], START)["auto_distance_m"] == 5150


def test_manual_override_wins(env):
    _sync(env, [env["msg"](REPORT)])
    p = participant(env)
    with env["db"].transaction():
        env["db"].execute(
            "UPDATE daily_results SET manual_distance_m=7000, manual_override=1,"
            " cleared=0 WHERE participant_id=? AND result_date=?",
            (p["id"], START.isoformat()))
    # re-sync must not overwrite the manual value
    _sync(env, [env["msg"](REPORT.replace("5.15", "9"))])
    c = cell(env, p["id"], START)
    assert c["manual_override"] == 1 and c["manual_distance_m"] == 7000
    from app.statistics import effective_distance
    assert effective_distance(c) == 7000


def test_manual_clear_persists(env):
    _sync(env, [env["msg"](REPORT)])
    p = participant(env)
    with env["db"].transaction():
        env["db"].execute(
            "UPDATE daily_results SET manual_override=1, cleared=1 WHERE id=?",
            (cell(env, p["id"], START)["id"],))
    _sync(env, [env["msg"](REPORT.replace("5.15", "9"))])
    from app.statistics import effective_distance
    assert effective_distance(cell(env, p["id"], START)) is None


def test_manual_reset_returns_auto(env):
    _sync(env, [env["msg"](REPORT)])
    p = participant(env)
    with env["db"].transaction():
        env["db"].execute(
            "UPDATE daily_results SET manual_distance_m=7000, manual_override=1 WHERE id=?",
            (cell(env, p["id"], START)["id"],))
        env["db"].execute(
            "UPDATE daily_results SET manual_override=0, cleared=0,"
            " manual_distance_m=NULL WHERE id=?",
            (cell(env, p["id"], START)["id"],))
    assert cell(env, p["id"], START)["auto_distance_m"] == 5150


def test_closed_day_not_changed_automatically(env):
    day2 = START + timedelta(days=1)
    _sync(env, [env["msg"](REPORT.replace("День 1, 14 декабря", "День 2, 15 декабря"),
                           mid=1, day=day2)])
    p = participant(env)
    # close the day
    with env["db"].transaction():
        env["db"].execute(
            "INSERT INTO challenge_days(challenge_id, day_date, status,"
            " closed_at) VALUES(?,?, 'closed', datetime('now'))",
            (env["cid"], day2.isoformat()))
    env["db"].commit()
    # participant edits the message after the day is closed
    edited = env["msg"](REPORT.replace("День 1, 14 декабря", "День 2, 15 декабря")
                        .replace("5.15", "99"), mid=1, day=day2)
    summary = _sync(env, [edited])
    assert cell(env, p["id"], day2)["auto_distance_m"] == 5150  # unchanged
    assert summary["closed_day_warnings"]


def test_closed_day_force_apply(env):
    day2 = START + timedelta(days=1)
    text = REPORT.replace("День 1, 14 декабря", "День 2, 15 декабря")
    _sync(env, [env["msg"](text, mid=1, day=day2)])
    p = participant(env)
    with env["db"].transaction():
        env["db"].execute(
            "INSERT INTO challenge_days(challenge_id, day_date, status,"
            " closed_at) VALUES(?,?, 'closed', datetime('now'))",
            (env["cid"], day2.isoformat()))
    env["db"].commit()
    edited = env["msg"](text.replace("5.15", "99"), mid=1, day=day2)
    _sync(env, [edited], force_closed=True)
    assert cell(env, p["id"], day2)["auto_distance_m"] == 99000


def test_team_conflict_flagged(env):
    _sync(env, [env["msg"](REPORT, sender_id=1, mid=1)])  # participant -> Жёлтые
    # same participant writes "Команда Чёрные"
    _sync(env, [env["msg"](REPORT.replace("Жёлтые", "Чёрные"), sender_id=1, mid=2)])
    row = env["db"].query_one(
        "SELECT parse_status FROM telegram_messages WHERE message_id=2")
    assert row["parse_status"] == "team_conflict"
    # participant team must not change automatically
    assert participant(env)["team_id"] == env["teams"]["Жёлтые"]


def test_unrecognized_goes_to_review(env):
    _sync(env, [env["msg"]("Команда Капитан\nДень 1, 14 декабря\nИтого: 5 км")])
    row = env["db"].query_one(
        "SELECT parse_status FROM telegram_messages WHERE message_id=100")
    assert row["parse_status"] == "unrecognized"


def test_chitchat_ignored(env):
    _sync(env, [env["msg"]("Привет всем!")])
    assert env["db"].query_one("SELECT COUNT(*) c FROM telegram_messages")["c"] == 0


def test_totals(env):
    _sync(env, [env["msg"](REPORT, sender_id=1, mid=1),
                env["msg"](REPORT.replace("5.15", "4.5")
                           .replace("День 1, 14 декабря", "День 2, 15 декабря"),
                           sender_id=1, mid=2, day=START + timedelta(days=1))])
    from app.statistics import build_stats
    st = build_stats(env["db"], "Europe/Moscow")
    assert st["configured"]
    p = st["participants"][0]
    assert p["total"] == 9.65
    team = st["teams"][0]
    assert team["total_km"] == 9.65


def test_close_passed_days(env):
    from datetime import datetime, timezone
    now = datetime(2024, 12, 16, 1, 0, tzinfo=timezone.utc)  # after cutoff of day 14.12 and 15.12
    closed = env["svc"].close_passed_days(now)
    assert START.isoformat() in closed
    row = env["db"].query_one(
        "SELECT status FROM challenge_days WHERE day_date=?",
        (START.isoformat(),))
    assert row["status"] == "closed"
