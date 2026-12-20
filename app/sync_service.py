"""Synchronization service: upsert parsed telegram messages, detect edits and
deletions, recompute daily results with manual-override priority and closed-day
protection.

Raw telegram messages are plain dicts:
    {message_id, sent_at (UTC iso), edit_date (UTC iso|None), sender_id,
     sender_name, username, text}
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import Settings
from .database import Database
from .parser import ChallengeContext, ParsedReport, parse_message

UTC = timezone.utc


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


def _challenge_row(db: Database):
    return db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")


def _teams_map(db: Database, challenge_id: int) -> dict[int, str]:
    return {r["id"]: r["name"] for r in db.query(
        "SELECT id, name FROM teams WHERE challenge_id=?", (challenge_id,))}


def load_context(db: Database, settings: Settings) -> ChallengeContext | None:
    ch = _challenge_row(db)
    if not ch:
        return None
    hh, mm = (int(x) for x in settings.day_cutoff.split(":"))
    aliases: dict[int, list[str]] = {}
    for r in db.query(
            "SELECT a.team_id, a.alias FROM team_aliases a "
            "JOIN teams t ON t.id = a.team_id WHERE t.challenge_id=?",
            (ch["id"],)):
        from .parser import normalize
        aliases.setdefault(r["team_id"], []).append(normalize(r["alias"]))
    # also treat the team's own display name as an alias
    for tid, name in _teams_map(db, ch["id"]).items():
        from .parser import normalize
        aliases.setdefault(tid, []).append(normalize(name))
    return ChallengeContext(
        start_date=date.fromisoformat(ch["start_date"]),
        end_date=date.fromisoformat(ch["end_date"]),
        tz=ZoneInfo(ch["timezone"]),
        cutoff_time=time(hh, mm),
        max_distance_m=int(settings.max_report_distance_km * 1000),
        team_aliases=aliases,
    )


class SyncService:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings
        self.ch = _challenge_row(db)

    # ------------------------------------------------------------------ sync
    def sync(self, messages: list[dict], sync_type: str = "periodic",
             authoritative: bool = False, period_from: str | None = None,
             period_to: str | None = None, force_closed: bool = False) -> dict:
        """Process a snapshot of messages. Returns a summary dict."""
        db = self.db
        started = _utcnow()
        summary = {"found": len(messages), "new": 0, "updated": 0,
                   "deleted": 0, "errors": 0, "status": "success",
                   "affected": set(), "closed_day_warnings": []}
        if self.ch is None:
            summary["status"] = "failed"
            summary["errors"] = 1
            return summary
        ctx = load_context(db, self.settings)
        chat_id = self.settings.forum_chat_id
        ordered_messages = []
        for raw in messages:
            try:
                ordered_messages.append((int(raw["message_id"]), raw))
            except (KeyError, TypeError, ValueError):
                summary["errors"] += 1
        seen_ids = {msg_id for msg_id, _ in ordered_messages}

        with db.transaction():
            # Remove missing messages first, so deleted reports cannot serve
            # as evidence for correcting a new report's date.
            if authoritative and not summary["errors"]:
                summary["deleted"] = self._detect_deleted(
                    seen_ids, ctx, chat_id, period_from, force_closed, summary)

            # Telegram returns newest first. Process older reports first so
            # the participant's history is available even on an initial sync.
            for _, raw in sorted(ordered_messages, key=lambda item: item[0]):
                try:
                    self._process_message(raw, ctx, chat_id, summary, force_closed)
                except Exception:
                    summary["errors"] += 1

            db.commit()

        # recompute affected (participant, date) cells outside of parsing tx
        affected = {(p, d) for (p, d) in summary.pop("affected", set())}
        for pid, d in sorted(affected):
            self.recompute_result(pid, d.isoformat(), force_closed, summary)

        db.execute(
            "INSERT INTO sync_logs(started_at, finished_at, sync_type, period_from,"
            " period_to, found_messages, new_records, updated_records,"
            " deleted_messages, errors, status, details) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (started, _utcnow(), sync_type, period_from, period_to,
             summary["found"], summary["new"], summary["updated"],
             summary["deleted"], summary["errors"],
             "partial" if summary["errors"] else summary["status"],
             "; ".join(summary["closed_day_warnings"])))
        db.commit()
        summary["affected"] = None
        return summary

    def _correct_repeated_date(self, parsed: ParsedReport, ctx: ChallengeContext,
                               participant, chat_id: int, msg_id: int,
                               sent_at: str, text: str) -> bool:
        """Recover a report whose author reused the previous day's heading."""
        if (parsed.status != "late" or participant is None
                or parsed.report_date is None or parsed.distance_m is None
                or parsed.distance_m > ctx.max_distance_m
                or not ctx.start_date <= parsed.report_date < ctx.end_date):
            return False

        next_date = parsed.report_date + timedelta(days=1)
        next_cutoff = datetime.combine(
            next_date + timedelta(days=1), ctx.cutoff_time, tzinfo=ctx.tz)
        if datetime.fromisoformat(sent_at) > next_cutoff:
            return False

        previous = self.db.query_one(
            "SELECT text FROM telegram_messages WHERE challenge_id=? AND chat_id=?"
            " AND participant_id=? AND report_date=? AND parse_status='ok'"
            " AND deleted=0 AND message_id<? AND sent_at<?"
            " ORDER BY sent_at DESC, message_id DESC LIMIT 1",
            (self.ch["id"], chat_id, participant["id"],
             parsed.report_date.isoformat(), msg_id, sent_at))
        # An identical resend may actually be a duplicate of yesterday's report.
        if previous is None or previous["text"] == text:
            return False

        next_day = (next_date - ctx.start_date).days + 1
        parsed.error = (f"Дата исправлена автоматически: день {parsed.day_number}, "
                        f"{parsed.report_date.isoformat()} → день {next_day}, "
                        f"{next_date.isoformat()} (за указанный день уже был отчёт участника)")
        parsed.report_date = next_date
        parsed.day_number = next_day
        parsed.status = "ok"
        parsed.ok = True
        return True

    # -------------------------------------------------------- message upsert
    def _process_message(self, raw: dict, ctx: ChallengeContext | None,
                         chat_id: int, summary: dict, force_closed: bool) -> None:
        db = self.db
        msg_id = int(raw["message_id"])
        text = raw.get("text") or ""
        sent_at = raw["sent_at"] if isinstance(raw["sent_at"], str) \
            else raw["sent_at"].isoformat()
        edit_date = raw.get("edit_date")
        if edit_date and not isinstance(edit_date, str):
            edit_date = edit_date.isoformat()

        existing = db.query_one(
            "SELECT * FROM telegram_messages WHERE chat_id=? AND message_id=?",
            (chat_id, msg_id))

        if ctx is None:
            return

        parsed = parse_message(text, datetime.fromisoformat(sent_at), ctx)
        # plain chit-chat is ignored and not stored
        if parsed.status == "not_report":
            return

        # participant lookup / creation
        participant = None
        tg_id = raw.get("sender_id")
        if parsed.status != "not_report" and tg_id:
            participant = db.query_one(
                "SELECT * FROM participants WHERE challenge_id=? AND telegram_user_id=?",
                (self.ch["id"], tg_id))
            if participant is None:
                now = _utcnow()
                team_id = parsed.team_id
                db.execute(
                    "INSERT INTO participants(challenge_id, telegram_user_id,"
                    " telegram_username, telegram_name, display_name, team_id,"
                    " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (self.ch["id"], tg_id, raw.get("username") or "",
                     raw.get("sender_name") or "", raw.get("sender_name") or "",
                     team_id, "active", now, now))
                participant = db.query_one(
                    "SELECT * FROM participants WHERE challenge_id=? AND telegram_user_id=?",
                    (self.ch["id"], tg_id))
                summary["new"] += 1
                db.audit("participant_auto_created", "participant",
                         participant["id"], None,
                         raw.get("sender_name") or str(tg_id), source="sync", commit=False)

        original_date = parsed.report_date
        corrected = self._correct_repeated_date(
            parsed, ctx, participant, chat_id, msg_id, sent_at, text)

        # team conflict with participant's known team
        status = parsed.status
        error = parsed.error
        if (parsed.ok and participant and participant["team_id"]
                and parsed.team_id != participant["team_id"]):
            status = "team_conflict"
            error = (f"команда в отчёте ({self._team_name(parsed.team_id)}) "
                     f"отличается от команды участника "
                     f"({self._team_name(participant['team_id'])})")
            parsed.team_id = None  # exclude from auto results

        # backfill: у участника ещё нет команды, а отчёт её указал
        if participant is not None and participant["team_id"] is None \
                and parsed.team_id is not None:
            db.execute(
                "UPDATE participants SET team_id=?, updated_at=? WHERE id=?",
                (parsed.team_id, _utcnow(), participant["id"]))

        # date change inside an edited message: recompute both days
        if existing:
            old_date = existing["report_date"]
            new_date = parsed.report_date.isoformat() if parsed.report_date else None
            changed = (existing["text"] != text or existing["edit_date"] != edit_date
                       or existing["deleted"] != 0 or existing["parse_status"] != status
                       or existing["distance_m"] != parsed.distance_m)
            if changed:
                summary["updated"] += 1
            if old_date and new_date and old_date != new_date:
                if existing["participant_id"]:
                    summary["affected"].add((existing["participant_id"],
                                             date.fromisoformat(old_date)))
                if parsed.report_date and existing["participant_id"]:
                    summary["affected"].add((existing["participant_id"],
                                             parsed.report_date))
            elif (changed and parsed.report_date and existing["participant_id"]):
                # дистанция/статус пересчитались при той же дате — обновить результат
                summary["affected"].add((existing["participant_id"],
                                         parsed.report_date))
            db.execute(
                "UPDATE telegram_messages SET text=?, team_name_raw=?, team_id=?,"
                " report_date=?, day_number=?, distance_m=?, edit_date=?,"
                " last_checked_at=?, deleted=0, parse_status=?, error_text=?,"
                " participant_id=COALESCE(?, participant_id) "
                "WHERE chat_id=? AND message_id=?",
                (text, (text.split("\n")[0][:120] if text else ""), parsed.team_id,
                 new_date, parsed.day_number, parsed.distance_m, edit_date,
                 _utcnow(), status, error,
                 participant["id"] if participant else None,
                 chat_id, msg_id))
        else:
            summary["new"] += 1
            db.execute(
                "INSERT INTO telegram_messages(challenge_id, chat_id, message_id,"
                " participant_id, text, team_name_raw, team_id, report_date,"
                " day_number, distance_m, sent_at, edit_date, last_checked_at,"
                " deleted, parse_status, error_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                (self.ch["id"], chat_id, msg_id,
                 participant["id"] if participant else None, text,
                 (text.split("\n")[0][:120] if text else ""), parsed.team_id,
                 parsed.report_date.isoformat() if parsed.report_date else None,
                 parsed.day_number, parsed.distance_m, sent_at, edit_date,
                 _utcnow(), status, error))

        # refresh participant name/username from telegram data
        if participant:
            db.execute(
                "UPDATE participants SET telegram_username=?, telegram_name=?,"
                " updated_at=? WHERE id=? AND ("
                "   COALESCE(telegram_username,'') != ? OR COALESCE(telegram_name,'') != ?)",
                (raw.get("username") or "", raw.get("sender_name") or "",
                 _utcnow(), participant["id"],
                 raw.get("username") or "", raw.get("sender_name") or ""))
            participant = db.query_one(
                "SELECT * FROM participants WHERE id=?", (participant["id"],))

        if parsed.ok and participant and parsed.report_date:
            summary["affected"].add((participant["id"], parsed.report_date))

        if corrected and status == "ok" and (
                existing is None or existing["parse_status"] != "ok"
                or existing["report_date"] != parsed.report_date.isoformat()
                or existing["error_text"] != error):
            db.audit("report_date_corrected", "telegram_message", msg_id,
                     old_value=original_date.isoformat(),
                     new_value=parsed.report_date.isoformat(),
                     source="sync", reason=error, commit=False)

    # ------------------------------------------------------- delete tracking
    def _detect_deleted(self, seen_ids: set[int], ctx: ChallengeContext | None,
                        chat_id: int, period_from: str | None,
                        force_closed: bool, summary: dict) -> int:
        db = self.db
        rows = db.query(
            "SELECT * FROM telegram_messages WHERE chat_id=? AND deleted=0",
            (chat_id,))
        deleted = 0
        for row in rows:
            if row["message_id"] in seen_ids:
                continue
            # skip messages outside the fetched period
            if period_from and row["sent_at"] < period_from:
                continue
            if row["parse_status"] == "not_report":
                continue
            db.execute(
                "UPDATE telegram_messages SET deleted=1, last_checked_at=? WHERE id=?",
                (_utcnow(), row["id"]))
            deleted += 1
            summary["updated"] += 1
            db.audit("message_deleted", "telegram_message", row["message_id"],
                     old_value="active", new_value="deleted", source="sync", commit=False)
            if row["participant_id"] and row["report_date"]:
                summary["affected"].add(
                    (row["participant_id"], date.fromisoformat(row["report_date"])))
        return deleted

    # ------------------------------------------------------------ results
    def _day_state(self, day: str):
        return self.db.query_one(
            "SELECT * FROM challenge_days WHERE challenge_id=? AND day_date=?",
            (self.ch["id"], day))

    def _team_name(self, team_id: int | None) -> str:
        if not team_id:
            return "—"
        row = self.db.query_one("SELECT name FROM teams WHERE id=?", (team_id,))
        return row["name"] if row else "—"

    def recompute_result(self, participant_id: int, day: str,
                         force_closed: bool = False, summary: dict | None = None) -> None:
        """Recompute one (participant, date) cell from active messages."""
        db = self.db
        day_row = self._day_state(day)
        closed = day_row and day_row["status"] == "closed" and not force_closed

        active = db.query_one(
            "SELECT * FROM telegram_messages WHERE participant_id=? AND report_date=?"
            " AND parse_status='ok' AND deleted=0"
            " ORDER BY sent_at DESC, id DESC LIMIT 1",
            (participant_id, day))
        auto_m = active["distance_m"] if active else None
        src_id = active["id"] if active else None

        existing = db.query_one(
            "SELECT * FROM daily_results WHERE participant_id=? AND result_date=?",
            (participant_id, day))

        if existing:
            if closed and (existing["auto_distance_m"] != auto_m
                           or existing["source_message_id"] != src_id):
                # do not change closed day automatically -> flag for admin
                if summary is not None:
                    summary["closed_day_warnings"].append(
                        f"день {day}: изменение отклонено (день закрыт), "
                        "требуется проверка администратором")
                self._mark_needs_review(day)
                db.execute(
                    "UPDATE telegram_messages SET last_checked_at=? WHERE id=?",
                    (_utcnow(), active["id"] if active else existing["id"]))
                db.commit()
                return
            db.execute(
                "UPDATE daily_results SET auto_distance_m=?, source_message_id=?,"
                " team_id=COALESCE((SELECT team_id FROM participants WHERE id=?), team_id),"
                " updated_at=? WHERE id=?",
                (auto_m, src_id, participant_id, _utcnow(), existing["id"]))
        else:
            if auto_m is None and src_id is None and not force_closed:
                # nothing ever reported for this day, keep table clean
                pass
            participant = db.query_one(
                "SELECT team_id FROM participants WHERE id=?", (participant_id,))
            db.execute(
                "INSERT INTO daily_results(challenge_id, participant_id, team_id,"
                " result_date, auto_distance_m, manual_distance_m, manual_override,"
                " cleared, source_message_id, updated_at)"
                " VALUES(?,?,?,?,?,NULL,0,0,?,?)",
                (self.ch["id"], participant_id,
                 participant["team_id"] if participant else None, day,
                 auto_m, src_id, _utcnow()))
        db.commit()

    def _mark_needs_review(self, day: str) -> None:
        db = self.db
        row = self._day_state(day)
        if row is None:
            db.execute(
                "INSERT INTO challenge_days(challenge_id, day_date, status,"
                " needs_review) VALUES(?,?,?,1)",
                (self.ch["id"], day))
        else:
            db.execute(
                "UPDATE challenge_days SET needs_review=1 WHERE challenge_id=? AND day_date=?",
                (self.ch["id"], day))

    # ----------------------------------------------------------- day closing
    def close_day(self, day: date) -> None:
        """Fix results of a finished day (idempotent)."""
        db = self.db
        day_str = day.isoformat()
        row = self._day_state(day_str)
        now = _utcnow()
        last_sync = db.query_one(
            "SELECT * FROM sync_logs WHERE status='success' "
            "ORDER BY started_at DESC LIMIT 1")
        synced_before_cutoff = bool(last_sync and last_sync["started_at"] <= now)
        needs_review = 1 if row is None or row["last_synced_at"] is None else 0
        if row is None:
            db.execute(
                "INSERT INTO challenge_days(challenge_id, day_date, status,"
                " last_synced_at, closed_at, needs_review) VALUES(?,?,?,?,?,?)",
                (self.ch["id"], day_str, "closed", now, now, needs_review))
        else:
            db.execute(
                "UPDATE challenge_days SET status='closed', closed_at=?,"
                " needs_review=CASE WHEN needs_review=1 OR last_synced_at IS NULL"
                " THEN 1 ELSE 0 END WHERE challenge_id=? AND day_date=?",
                (now, self.ch["id"], day_str))
        db.audit("day_closed", "challenge_day", day_str,
                 old_value=row["status"] if row else None,
                 new_value="closed", source="system")
        db.commit()

    def close_passed_days(self, now_utc: datetime | None = None) -> list[str]:
        """Close all challenge days whose cutoff has passed. Returns closed days."""
        db = self.db
        now_utc = now_utc or datetime.now(UTC)
        ctx = load_context(db, self.settings)
        closed = []
        day = ctx.start_date
        today_local = now_utc.astimezone(ctx.tz).date()
        while day < today_local and day <= ctx.end_date:
            cutoff_passed = datetime.combine(
                day + timedelta(days=1), ctx.cutoff_time, tzinfo=ctx.tz) <= now_utc
            row = self._day_state(day.isoformat())
            if cutoff_passed and (row is None or row["status"] != "closed"):
                self.close_day(day)
                closed.append(day.isoformat())
            day += timedelta(days=1)
        return closed
