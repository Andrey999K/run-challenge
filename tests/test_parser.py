"""Parser unit tests: teams, dates, distances, edge cases."""
from datetime import date, timedelta

import pytest

from conftest import REPORT, START  # noqa
from app.parser import (match_team, normalize, parse_distance, parse_message)


def test_normalize_yo_and_emoji():
    assert normalize("Жëлтые 💪") == "желтые"
    assert normalize("  Команда   Чёрных  ") == "команда черных"


def test_correct_report(env):
    r = parse_message(REPORT, _sent(env, 1), env["ctx"])
    assert r.ok and r.status == "ok"
    assert r.team_id == env["teams"]["Жёлтые"]
    assert r.day_number == 1
    assert r.report_date == START
    assert r.distance_m == 5150


def test_team_yo_variant(env):
    for text in ("Команда Жёлтые", "Команда Желтые", "Команда Жëлтые 💪",
                 "Команда Жёлтых", "Команда желтых", "ЖЕЛТЫЕ",
                 "Команда жёлтых", "Жёлтая команда", "Жёлтенькие"):
        r = parse_message(f"{text}\nДень 1, 14 декабря\nИтого: 5 км",
                          _sent(env, 1), env["ctx"])
        assert r.ok and r.team_id == env["teams"]["Жёлтые"], text


def test_team_black_variants(env):
    for text in ("Команда Чёрные", "Команда Черных", "Команда Чёрных 🖤",
                 "ЧЕРНЫЕ", "Команда чёрных", "Чёрная команда",
                 "Чёрненькие", "Афроамериканцы"):
        r = parse_message(f"{text}\nДень 1, 14 декабря\nИтого: 5 км",
                          _sent(env, 1), env["ctx"])
        assert r.ok and r.team_id == env["teams"]["Чёрные"], text


def test_custom_synonym(env):
    env["db"].execute(
        "INSERT INTO team_aliases(team_id, alias) VALUES(?, 'капитан')",
        (env["teams"]["Жёлтые"],))
    env["db"].commit()
    ctx = _reload_ctx(env)
    r = parse_message("Команда Капитан\nДень 1, 14 декабря\nИтого: 5 км",
                      _sent(env, 1), ctx)
    assert r.ok and r.team_id == env["teams"]["Жёлтые"]


def test_distance_formats(env):
    cases = {
        "Итого: 5.15 км": 5150,
        "Итого: 5,15 км": 5150,
        "Итого 5.15 км": 5150,
        "Итого: 5 км": 5000,
        "ИТОГО: 10,75 КМ": 10750,
        "Итого: 5.15км": 5150,
        "Итого — 5,5 км": 5500,
        "Итого: 5.15 km": 5150,
        # реальные форматы из чата
        "Сегодня - 17 км": 17000,
        "Сегодня: 30км (11.11+13.7+5.2)": 30000,
        "Всего: 72.3км": 72300,
        "Сегодня - 17 км Всего - 38 км": 17000,  # сегодня приоритетнее
        "Итого - 6 км": 6000,
        "Итого 10.01 км": 10010,
        "Итого: 17.31+19+3.02=39.33 км": 39330,  # сумма после '='
        "0,5 км": 500,       # голое значение без метки
        "11 км": 11000,
    }
    for line, meters in cases.items():
        assert parse_distance(line)[0] == meters, line


def test_distance_today_over_total(env):
    r = parse_message("Черные (Ярослав)\nДень 2, 15.12\nСегодня: 7км\nИтого: 13км",
                      _sent(env, 2, day=date(2024, 12, 15)), env["ctx"])
    assert r.ok and r.distance_m == 7000


def test_distance_itogo_over_vsego(env):
    # «итого» — дневной результат, «всего» — накопительный итог челленджа;
    # при наличии обеих меток берём «итого» (реальный кейс: отредактировали
    # «итого: 12 км» на «итого: 5 км\nвсего: 12 км» — ячейка осталась 12)
    assert parse_distance("итого: 5 км\nвсего: 12 км")[0] == 5000
    assert parse_distance("всего: 12 км\nитого: 5 км")[0] == 5000
    # без «итого» — «всего» остаётся запасным вариантом
    assert parse_distance("всего: 12 км")[0] == 12000


def test_distance_no_label_unrecognized(env):
    assert parse_distance("привет, бежал today")[0] is None


def test_zero_distance(env):
    r = parse_message("Команда Жёлтые\nДень 1, 14 декабря\nИтого: 0 км",
                      _sent(env, 1), env["ctx"])
    assert r.ok and r.distance_m == 0


def test_negative_distance(env):
    r = parse_message("Команда Жёлтые\nДень 1, 14 декабря\nИтого: -5 км",
                      _sent(env, 1), env["ctx"])
    assert not r.ok and r.status == "unrecognized"


def test_invalid_date(env):
    r = parse_message("Команда Жёлтые\nДень 32, 45 декабря\nИтого: 5 км",
                      _sent(env, 1), env["ctx"])
    assert not r.ok


def test_day_with_slash_suffix(env):
    r = parse_message("Команда Жёлтых 🟡\nРина\nДень 2/30 - 15 декабря\nИтого - 6 км",
                      _sent(env, 1, day=date(2024, 12, 15)), env["ctx"])
    assert r.ok and r.report_date == date(2024, 12, 15) and r.day_number == 2


def test_day_number_hidden_by_emoji(env):
    r = parse_message("Команда желтых Ксения\nДень 🔠 15.12\nИтого 10.01 км",
                      _sent(env, 1, day=date(2024, 12, 15)), env["ctx"])
    assert r.ok and r.report_date == date(2024, 12, 15) and r.day_number == 2


def test_day_without_date_restored_from_number(env):
    r = parse_message("День 2 \n0,5 км\n\nЧерные",
                      _sent(env, 1, day=date(2024, 12, 15)), env["ctx"])
    assert r.ok and r.report_date == date(2024, 12, 15) and r.day_number == 2


def test_km_number_not_mistaken_for_date(env):
    # «День 1\n1 км\nЧерные» — «1 км» это дистанция, а не дата «1.01»
    r = parse_message("День 1 \n1 км \nЧерные \n\n(для истории)",
                      _sent(env, 1, day=date(2024, 12, 15)), env["ctx"])
    # отчёт за день 1 (14.12), отправлен 15.12 — уже поздно, не засчитывается
    assert r.status == "late"
    assert r.report_date == START and r.day_number == 1


def test_decimal_km_after_day_not_mistaken_for_date(env):
    r = parse_message("День 2 \n1.5 км \nЧёрные",
                      _sent(env, 2, day=START + timedelta(days=1)),
                      env["ctx"])
    assert r.ok and r.report_date == START + timedelta(days=1)
    assert r.distance_m == 1500


def test_day_date_mismatch(env):
    r = parse_message("Команда Жёлтые\nДень 5, 14 декабря\nИтого: 5 км",
                      _sent(env, 1), env["ctx"])
    assert not r.ok and "не соответствует" in r.error


def test_month_rollover(env):
    r = parse_message("Команда Жёлтые\nДень 19, 1 января\nИтого: 5 км",
                      _sent(env, 1), env["ctx"])
    assert r.ok and r.report_date == date(2025, 1, 1) and r.day_number == 19


def test_year_rollover(env):
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    from app.parser import ChallengeContext
    ctx = ChallengeContext(
        start_date=date(2024, 12, 25), end_date=date(2025, 2, 1),
        tz=ZoneInfo("Europe/Moscow"), team_aliases=env["ctx"].team_aliases)
    r = parse_message("Команда Чёрные\nДень 8, 1 января\nИтого: 5 км",
                      datetime(2025, 1, 1, 12, 0, tzinfo=ctx.tz).astimezone(
                          timezone.utc), ctx)
    assert r.ok and r.report_date == date(2025, 1, 1)


def test_report_after_day_end(env):
    # sent 16 декабря at 10:00 but the report is for 15 декабря -> late
    r = parse_message("Команда Жёлтые\nДень 2, 15 декабря\nИтого: 5 км",
                      _sent(env, 1, day=date(2024, 12, 16), hour=10), env["ctx"])
    assert not r.ok and r.status == "late"


def test_report_without_day_marker(env):
    # «Команда Жёлтых 💛\nРина, 22 декабря\n3.11 км» — без «День N», дата и
    # дистанция есть; номер дня восстанавливается из даты
    r = parse_message("Команда Жёлтых 💛\nРина, 22 декабря \n3.11 км",
                      _sent(env, 1, day=date(2024, 12, 22)), env["ctx"])
    assert r.ok and r.status == "ok"
    assert r.team_id == env["teams"]["Жёлтые"]
    assert r.report_date == date(2024, 12, 22)
    assert r.day_number == (date(2024, 12, 22) - START).days + 1
    assert r.distance_m == 3110


def test_date_without_day_marker_and_distance_not_report(env):
    # дата есть, но нет дистанции — не отчёт
    r = parse_message("Команда Жёлтых\n22 декабря", _sent(env, 1), env["ctx"])
    assert r.status == "not_report"


def test_not_a_report_is_ignored(env):
    r = parse_message("Всем привет, как дела?", _sent(env, 1), env["ctx"])
    assert r.status == "not_report"


def test_chitchat_with_km_and_today_is_ignored(env):
    # слово «сегодня» + «1.5 км» в болтовне — не отчёт
    text = ("У меня сегодня телефон от холода выключился, достроил\n"
            "до дома оставшиеся 1.5 км (чуть позже выложу).")
    r = parse_message(text, _sent(env, 1), env["ctx"])
    assert r.status == "not_report"


def test_ambiguous_team(env):
    # both teams mentioned -> no guess
    r = parse_message("Команда Жёлтые и Чёрные\nДень 1, 14 декабря\nИтого: 5 км",
                      _sent(env, 1), env["ctx"])
    assert not r.ok and r.team_id is None


def _sent(env, sender, day=None, hour=12):
    from datetime import datetime, timedelta, timezone
    d = day or START
    return datetime.combine(d, datetime.min.time(),
                            tzinfo=env["ctx"].tz) + timedelta(hours=hour)


def _reload_ctx(env):
    from app.sync_service import load_context
    return load_context(env["db"], env["settings"])