"""Report message parser: team names, day/date and distance extraction.

Pure regular expressions + text normalisation. No AI/OCR. Distances are
returned as integer meters (5.15 km -> 5150 m) to avoid float drift.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5,
    "июня": 6, "июля": 7, "августа": 8, "сентября": 9,
    "октября": 10, "ноября": 11, "декабря": 12,
    # short forms
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "июн": 6, "июл": 7,
    "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF"
    "\U00002B00-\U00002BFF\uFE0F\u200d]+"
)
_SEP_RE = re.compile(r"[,.\-—:]*")

DAY_RE = re.compile(r"(?:день\s*(\d{1,2})\b|(\d{1,2})\s*день\b)", re.IGNORECASE)
# число с месяцем словами: «22 декабря», «22/12», «22.12» (без «N км»)
MONTH_RE = re.compile(
    r"(\d{1,2})\s*(?:[.,/\-—:]?\s*([а-я]{3,12})|(\d{1,2})(?!\s*(?:км|km|километр\w*)))",
    re.IGNORECASE)
_NUM = r"\d+(?:[.,]\d{1,4})?"
# выражение вида «17.31+19+3.02=39.33 км»: берём значение после последнего '='
EQ_RE = re.compile(
    r"(?:" + _NUM + r"(?:\s*[+\-]\s*" + _NUM + r")*)"
    r"\s*=\s*([+\-]?\s*" + _NUM + r")\s*(км|km|километр\w*)?",
    re.IGNORECASE,
)
LABEL_RE = re.compile(
    r"(сегодня|итого|всего)\s*[:\-—=]?\s*([+\-]?\s*" + _NUM + r")"
    r"\s*(км|km|километр\w*)?",
    re.IGNORECASE,
)
BARE_RE = re.compile(r"([+\-]?\s*" + _NUM + r")\s*(км|km|километр\w*)", re.IGNORECASE)
LABEL_HINT_RE = re.compile(
    r"(?:сегодня|итого|всего)\s*[:\-—=]?\s*\d", re.IGNORECASE)


def normalize(text: str) -> str:
    """Lowercase, NFKC, ё/ë -> е, strip emoji and extra whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.lower().replace("ë", "е").replace("ё", "е")
    text = text.replace("*", " ")  # markdown bold/italic в отчётах
    text = _EMOJI_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


@dataclass
class ChallengeContext:
    start_date: date
    end_date: date
    tz: ZoneInfo
    cutoff_time: time = time(0, 0)
    max_distance_m: int = 100_000
    team_aliases: dict[int, list[str]] = None  # team_id -> normalised aliases

    def __post_init__(self):
        if self.team_aliases is None:
            self.team_aliases = {}


@dataclass
class ParsedReport:
    ok: bool
    status: str = "ok"          # ok|unrecognized|late|suspicious|not_report
    error: str = ""
    team_id: int | None = None
    day_number: int | None = None
    report_date: date | None = None
    distance_m: int | None = None


def _stem_in(text: str, alias: str) -> bool:
    """Weak match: alias prefix (>=4 chars) present in text."""
    stem = alias[:4]
    return len(stem) >= 4 and stem in text


def match_team(text: str, ctx: ChallengeContext) -> int | None:
    """Return team_id or None if not found / ambiguous. Never guesses."""
    norm = normalize(text)
    strong: set[int] = set()
    weak: set[int] = set()
    for team_id, aliases in ctx.team_aliases.items():
        for alias in aliases:
            if not alias:
                continue
            if alias in norm:
                strong.add(team_id)
                break
            if _stem_in(norm, alias):
                weak.add(team_id)
    if len(strong) == 1:
        return next(iter(strong))
    if not strong and len(weak) == 1:
        return next(iter(weak))
    return None


def _parse_day_date(text: str, ctx: ChallengeContext) -> tuple[int | None, date | None, str]:
    """Extract day number and report date. Returns (day, date, error)."""
    low = normalize(text)
    m = DAY_RE.search(low)
    if not m:
        # формата «День N» нет: ищем дату вида «22 декабря» — номер дня
        # восстановим из даты ниже
        return _parse_month_date(low, None, ctx)
    day_number = int(m.group(1) or m.group(2))
    rest = low[m.end():]
    rest = re.sub(r"^\s*[,.\-—:]*\s*", "", rest)

    # «День 2/30 - 15 декабря»: убираем «/NN» после номера дня
    rest = re.sub(r"^/\s*\d{1,2}\b\s*", "", rest)

    day_val = month_val = None
    # numeric month: 15.12 or 15/12; «1.5 км» — дистанция, не дата
    m2 = re.match(r"(\d{1,2})\s*[./]\s*(\d{1,2})(?!\s*(?:км|km|километр\w*))", rest)
    if m2:
        d2, mo2 = int(m2.group(1)), int(m2.group(2))
        if 1 <= d2 <= 31 and 1 <= mo2 <= 12:
            day_val, month_val = d2, mo2
    if day_val is None:
        m3 = re.match(r"(\d{1,2})\s*[.,/\-—:]?\s*([а-я]{3,12})", rest)
        if m3:
            word = m3.group(2)
            mv = MONTHS.get(word) or MONTHS.get(word[:3])
            if mv:
                day_val = int(m3.group(1))
                month_val = mv
    if day_val is None or month_val is None:
        # «День 15.12» (номер дня потерялся, например под эмодзи):
        # захваченное число — день месяца, хвост — месяц
        m4 = re.match(
            r"^(\d{1,2})\b(?!\s*(?:[.,/\-—:]\s*\d|км|km|километр\w*))", rest)
        if m4 and 1 <= day_number <= 31 and 1 <= int(m4.group(1)) <= 12:
            day_val, month_val = day_number, int(m4.group(1))
            day_number = None  # номер дня восстановим из даты ниже
    if (day_val is None or month_val is None
            or not 1 <= month_val <= 12 or not 1 <= day_val <= 31):
        # даты нет вовсе («День 2» без даты) — восстанавливаем из номера дня
        if month_val is None and day_val is None:
            candidate = ctx.start_date + timedelta(days=day_number - 1)
            if ctx.start_date <= candidate <= ctx.end_date:
                return day_number, candidate, ""
        return None, None, "не удалось распознать дату отчёта"

    return _finalize_day_date(day_val, month_val, day_number, ctx)


def _parse_month_date(low: str, day_number: int | None,
                      ctx: ChallengeContext) -> tuple[int | None, date | None, str]:
    """Extract date without «День N» marker (e.g. «Рина, 22 декабря»)."""
    day_val = month_val = None
    for m in MONTH_RE.finditer(low):
        if m.group(2):
            word = m.group(2)
            mv = MONTHS.get(word) or MONTHS.get(word[:3])
            if mv:
                day_val, month_val = int(m.group(1)), mv
                break
        else:
            d, mo = int(m.group(1)), int(m.group(3))
            if 1 <= d <= 31 and 1 <= mo <= 12:
                day_val, month_val = d, mo
                break
    if day_val is None or month_val is None:
        return None, None, "не найдена дата вида «22 декабря»"
    return _finalize_day_date(day_val, month_val, day_number, ctx)


def _finalize_day_date(day_val: int, month_val: int,
                       day_number: int | None,
                       ctx: ChallengeContext) -> tuple[int | None, date | None, str]:
    """Pick a year in the challenge window and derive the day number."""
    # pick a year that fits the challenge window
    report_date = None
    for year in (ctx.start_date.year, ctx.start_date.year + 1):
        try:
            candidate = date(year, month_val, day_val)
        except ValueError:
            continue
        if ctx.start_date <= candidate <= ctx.end_date:
            report_date = candidate
            break
    if report_date is None:
        try:
            report_date = date(ctx.start_date.year, month_val, day_val)
        except ValueError:
            return None, None, "некорректная дата отчёта"
    if day_number is None:
        day_number = (report_date - ctx.start_date).days + 1
    return day_number, report_date, ""


def _meters(raw: str) -> int:
    return int((Decimal(raw.replace(",", ".").replace(" ", "")) * 1000)
               .quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _num_ok(raw: str) -> bool:
    r = raw.replace(" ", "")
    return not r.startswith("-") and not r.startswith("+")


def parse_distance(text: str) -> tuple[int | None, str]:
    """Extract today's distance in integer meters.

    Priority: sum expression after '=', then «Сегодня», then «Итого» (day
    total), then «Всего» (challenge total), then a bare «N км» fallback.
    «Итого» wins over «Всего»: в отчётах «итого» — дневной результат, а
    «всего» — накопительный итог за весь челлендж. Never guesses negatives.
    """
    low = normalize(text)

    m = EQ_RE.search(low)
    if m and _num_ok(m.group(1)):
        try:
            return _meters(m.group(1)), ""
        except InvalidOperation:
            pass

    labels = list(LABEL_RE.finditer(low))
    today = [x for x in labels if x.group(1) == "сегодня"]
    total = [x for x in labels if x.group(1) == "итого"]
    whole = [x for x in labels if x.group(1) == "всего"]
    chosen = (today[0] if today else
              total[-1] if total else
              whole[-1] if whole else None)
    if chosen and _num_ok(chosen.group(2)):
        try:
            return _meters(chosen.group(2)), ""
        except InvalidOperation:
            pass

    m = BARE_RE.search(low)
    if m and _num_ok(m.group(1)):
        try:
            return _meters(m.group(1)), ""
        except InvalidOperation:
            pass

    return None, "не найдена дистанция вида «Итого: 5.15 км»"


def _is_report_candidate(text: str) -> bool:
    """True if the message looks like a challenge report (else ignore)."""
    low = normalize(text)
    if not low:
        return False
    if DAY_RE.search(low):
        return True
    if LABEL_HINT_RE.search(low):
        return True
    # без «День N» и меток: команда + дата («22 декабря») + дистанция
    return bool(MONTH_RE.search(low)) and bool(BARE_RE.search(low))


def parse_message(text: str, sent_at_utc: datetime, ctx: ChallengeContext) -> ParsedReport:
    """Parse one telegram message text. Never raises."""
    try:
        if not _is_report_candidate(text):
            return ParsedReport(ok=False, status="not_report")

        day_number, report_date, err = _parse_day_date(text, ctx)
        if err:
            return ParsedReport(ok=False, status="unrecognized", error=err)

        distance_m, err = parse_distance(text)
        if err:
            return ParsedReport(ok=False, status="unrecognized", error=err,
                                day_number=day_number, report_date=report_date)

        expected_day = (report_date - ctx.start_date).days + 1
        if day_number != expected_day:
            return ParsedReport(
                ok=False, status="unrecognized",
                error=f"номер дня {day_number} не соответствует дате "
                      f"{report_date.isoformat()} (ожидался день {expected_day})",
                day_number=day_number, report_date=report_date, distance_m=distance_m)

        team_id = match_team(text, ctx)
        if team_id is None:
            return ParsedReport(
                ok=False, status="unrecognized",
                error="название команды не распознано или неоднозначно",
                day_number=day_number, report_date=report_date, distance_m=distance_m)

        # late report: sent after the report-day cutoff in challenge tz
        sent_local = sent_at_utc.astimezone(ctx.tz)
        cutoff_dt = datetime.combine(
            report_date + timedelta(days=1), ctx.cutoff_time, tzinfo=ctx.tz)
        if sent_local > cutoff_dt:
            return ParsedReport(
                ok=False, status="late",
                error=f"отчёт отправлен позже окончания отчётного дня "
                      f"({cutoff_dt.isoformat()})",
                team_id=team_id, day_number=day_number,
                report_date=report_date, distance_m=distance_m)

        if distance_m > ctx.max_distance_m:
            return ParsedReport(
                ok=False, status="suspicious",
                error=f"дистанция {distance_m / 1000:.2f} км превышает максимум "
                      f"{ctx.max_distance_m / 1000:.0f} км — требуется проверка",
                team_id=team_id, day_number=day_number,
                report_date=report_date, distance_m=distance_m)

        return ParsedReport(ok=True, status="ok", team_id=team_id,
                            day_number=day_number, report_date=report_date,
                            distance_m=distance_m)
    except Exception as exc:  # never crash on a weird message
        return ParsedReport(ok=False, status="unrecognized",
                            error=f"внутренняя ошибка разбора: {exc}")