"""Application configuration loaded from environment / .env file."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_VERSION = "1.0.0"


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _env_int(key: str, default: int) -> int:
    raw = _env(key)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_bool(key: str, default: bool = False) -> bool:
    raw = _env(key).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _path(key: str, default: str) -> Path:
    raw = _env(key)
    p = Path(raw) if raw else Path(default)
    if not p.is_absolute():
        p = BASE_DIR / p
    return p


@dataclass
class Settings:
    host: str = "127.0.0.1"
    port: int = 8091
    log_level: str = "INFO"

    secret_key: str = ""
    demo_mode: bool = False

    challenge_name: str = "Беговой челлендж"
    challenge_start: str = ""  # YYYY-MM-DD
    challenge_end: str = ""    # YYYY-MM-DD
    challenge_tz: str = "Europe/Moscow"
    day_cutoff: str = "00:00"  # HH:MM in challenge tz
    max_report_distance_km: float = 100.0

    api_id: int = 0
    api_hash: str = ""
    phone_number: str = ""
    forum_chat_id: int = 0
    forum_topic_id: int = 0
    telegram_session_path: Path = field(default_factory=lambda: Path("data/telegram.session"))

    sync_interval_seconds: int = 60

    public_password: str = ""

    database_path: Path = field(default_factory=lambda: Path("data/app.db"))
    demo_database_path: Path = field(default_factory=lambda: Path("data/demo.db"))
    backup_dir: Path = field(default_factory=lambda: Path("backups"))

    @property
    def telegram_configured(self) -> bool:
        return bool(self.api_id and self.api_hash and self.phone_number
                    and self.forum_chat_id and self.forum_topic_id)

    @property
    def is_demo(self) -> bool:
        return self.demo_mode


def load_settings() -> Settings:
    s = Settings()
    s.host = _env("APP_HOST", "127.0.0.1")
    s.port = _env_int("APP_PORT", 8091)
    s.log_level = _env("LOG_LEVEL", "INFO").upper()
    # empty SECRET_KEY (e.g. demo runs) gets a random ephemeral key;
    # sessions then only survive until restart
    s.secret_key = _env("SECRET_KEY") or secrets.token_urlsafe(32)
    s.demo_mode = _env_bool("DEMO_MODE")

    s.challenge_name = _env("CHALLENGE_NAME", "Беговой челлендж")
    s.challenge_start = _env("CHALLENGE_START")
    s.challenge_end = _env("CHALLENGE_END")
    s.challenge_tz = _env("CHALLENGE_TZ", "Europe/Moscow")
    s.day_cutoff = _env("DAY_CUTOFF", "00:00")
    try:
        s.max_report_distance_km = float(_env("MAX_REPORT_DISTANCE_KM", "100").replace(",", "."))
    except ValueError:
        s.max_report_distance_km = 100.0

    try:
        s.api_id = int(_env("API_ID", "0") or 0)
    except ValueError:
        s.api_id = 0
    s.api_hash = _env("API_HASH")
    s.phone_number = _env("PHONE_NUMBER")
    try:
        s.forum_chat_id = int(_env("FORUM_CHAT_ID", "0") or 0)
    except ValueError:
        s.forum_chat_id = 0
    try:
        s.forum_topic_id = int(_env("FORUM_TOPIC_ID", "0") or 0)
    except ValueError:
        s.forum_topic_id = 0
    s.telegram_session_path = _path("TELEGRAM_SESSION_PATH", "data/telegram.session")

    s.sync_interval_seconds = max(10, _env_int("SYNC_INTERVAL_SECONDS", 60))

    s.public_password = _env("PUBLIC_PASSWORD")

    s.database_path = _path("DATABASE_PATH", "data/app.db")
    s.demo_database_path = _path("DEMO_DATABASE_PATH", "data/demo.db")
    s.backup_dir = _path("BACKUP_DIR", "backups")
    return s


settings = load_settings()