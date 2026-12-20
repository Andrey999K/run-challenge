"""SQLite database access layer: connection factory, migrations, helpers.

All SQL is parameterised. WAL mode + busy timeout + foreign keys are enabled
on every connection. Migrations are code-based (list of steps) tracked in the
``schema_meta`` table.
"""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS challenges (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    start_date  TEXT NOT NULL,               -- YYYY-MM-DD (challenge tz)
    end_date    TEXT NOT NULL,               -- YYYY-MM-DD (challenge tz)
    timezone    TEXT NOT NULL DEFAULT 'Europe/Moscow',
    settings    TEXT NOT NULL DEFAULT '{}',  -- JSON: cutoff, max_distance_km, sync_interval
    status      TEXT NOT NULL DEFAULT 'active'  -- active | finished
);

CREATE TABLE IF NOT EXISTS teams (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    challenge_id INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    color        TEXT NOT NULL DEFAULT '#888888'
);

CREATE TABLE IF NOT EXISTS team_aliases (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    alias   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_team_aliases_unique ON team_aliases(team_id, alias);

CREATE TABLE IF NOT EXISTS participants (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    challenge_id     INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    telegram_user_id INTEGER,
    telegram_username TEXT,
    telegram_name    TEXT,
    display_name     TEXT,
    team_id          INTEGER REFERENCES teams(id) ON DELETE SET NULL,
    status           TEXT NOT NULL DEFAULT 'active',  -- active | hidden | archived | merged
    merged_into      INTEGER REFERENCES participants(id) ON DELETE SET NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_participants_tg
    ON participants(challenge_id, telegram_user_id) WHERE telegram_user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_participants_team ON participants(team_id);

CREATE TABLE IF NOT EXISTS telegram_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    challenge_id    INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    chat_id         INTEGER NOT NULL,
    message_id      INTEGER NOT NULL,
    participant_id  INTEGER REFERENCES participants(id) ON DELETE SET NULL,
    text            TEXT NOT NULL DEFAULT '',
    team_name_raw   TEXT,
    team_id         INTEGER,
    report_date     TEXT,                    -- YYYY-MM-DD in challenge tz
    day_number      INTEGER,
    distance_m      INTEGER,                 -- integer meters
    sent_at         TEXT NOT NULL,           -- UTC ISO
    edit_date       TEXT,                    -- UTC ISO
    last_checked_at TEXT,
    deleted         INTEGER NOT NULL DEFAULT 0,
    parse_status    TEXT NOT NULL DEFAULT 'ok', -- ok|unrecognized|team_conflict|late|suspicious|ignored
    error_text      TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_unique ON telegram_messages(chat_id, message_id);
CREATE INDEX IF NOT EXISTS idx_messages_participant ON telegram_messages(participant_id);
CREATE INDEX IF NOT EXISTS idx_messages_status ON telegram_messages(parse_status);
CREATE INDEX IF NOT EXISTS idx_messages_sent ON telegram_messages(sent_at);

CREATE TABLE IF NOT EXISTS daily_results (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    challenge_id       INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    participant_id     INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    team_id            INTEGER,
    result_date        TEXT NOT NULL,        -- YYYY-MM-DD in challenge tz
    auto_distance_m    INTEGER,
    manual_distance_m  INTEGER,
    manual_override    INTEGER NOT NULL DEFAULT 0,  -- manual value wins (incl. cleared=0)
    cleared            INTEGER NOT NULL DEFAULT 0,  -- manual clear overrides everything
    source_message_id  INTEGER,
    updated_at         TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_daily_results_unique
    ON daily_results(participant_id, result_date);

CREATE TABLE IF NOT EXISTS challenge_days (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    challenge_id    INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
    day_date        TEXT NOT NULL,           -- YYYY-MM-DD in challenge tz
    status          TEXT NOT NULL DEFAULT 'open',   -- open | closed | needs_review
    last_synced_at  TEXT,
    closed_at       TEXT,
    needs_review    INTEGER NOT NULL DEFAULT 0,
    UNIQUE(challenge_id, day_date)
);

CREATE TABLE IF NOT EXISTS admins (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE,
    password_hash  TEXT NOT NULL,
    last_login_at  TEXT
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ip         TEXT NOT NULL,
    username   TEXT NOT NULL,
    success    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup
    ON login_attempts(ip, username, created_at);

CREATE TABLE IF NOT EXISTS sync_logs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    sync_type         TEXT NOT NULL,   -- initial|periodic|manual|closed_day
    period_from       TEXT,
    period_to         TEXT,
    found_messages    INTEGER NOT NULL DEFAULT 0,
    new_records       INTEGER NOT NULL DEFAULT 0,
    updated_records   INTEGER NOT NULL DEFAULT 0,
    deleted_messages  INTEGER NOT NULL DEFAULT 0,
    errors            INTEGER NOT NULL DEFAULT 0,
    status            TEXT NOT NULL DEFAULT 'running', -- running|success|failed|partial
    details           TEXT
);
CREATE INDEX IF NOT EXISTS idx_sync_logs_started ON sync_logs(started_at);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    action      TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id   TEXT,
    old_value   TEXT,
    new_value   TEXT,
    source      TEXT NOT NULL DEFAULT 'admin',  -- admin|sync|system
    reason      TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at);
"""


class Database:
    """Thin wrapper over sqlite3 with migrations and helpers."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._local = threading.local()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._connect()
            self._local.conn = c
        return c

    def _init_schema(self) -> None:
        with self.conn:
            self.conn.executescript(_SCHEMA_SQL)
            cur = self.conn.execute(
                "SELECT value FROM schema_meta WHERE key='version'")
            row = cur.fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO schema_meta(key, value) VALUES('version', ?)",
                    (str(SCHEMA_VERSION),))
            # Future migrations: compare int(row['value']) < N and upgrade here.

    # --- generic helpers -------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, tuple(params))

    def executemany(self, sql: str, seq: Iterable[Iterable[Any]]) -> None:
        self.conn.executemany(sql, [tuple(p) for p in seq])

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def commit(self) -> None:
        self.conn.commit()

    def transaction(self):
        ctx = self

        class _T:
            def __enter__(self):
                ctx.conn.execute("BEGIN")
                return ctx

            def __exit__(self, exc_type, exc, tb):
                if exc_type is None:
                    ctx.conn.commit()
                else:
                    ctx.conn.rollback()
                return False

        return _T()

    # --- app helpers ------------------------------------------------------
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.query_one("SELECT value FROM schema_meta WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO schema_meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        self.commit()

    def audit(self, action: str, object_type: str, object_id: Any = None,
              old_value: str = "", new_value: str = "",
              source: str = "admin", reason: str = "", *, commit: bool = True) -> None:
        from datetime import datetime, timezone
        self.execute(
            "INSERT INTO audit_logs(created_at, action, object_type, object_id, "
            "old_value, new_value, source, reason) VALUES(?,?,?,?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(), action, object_type,
             str(object_id) if object_id is not None else None,
             old_value, new_value, source, reason))
        if commit:
            self.commit()
