"""Резервное копирование SQLite через безопасный Backup API.

Запуск:
  python scripts/backup.py            — создать копию
  python scripts/backup.py restore <файл> — восстановить из копии
  python scripts/backup.py prune      — удалить копии старше 14 дней

Копии хранятся в BACKUP_DIR (.env, по умолчанию backups/), проверяются
через PRAGMA integrity_check и НЕ включают Telegram-сессию.
Держите каталог копий вне публичного доступа веб-сервера.
"""
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402

RETENTION_DAYS = 14


def backup() -> Path:
    src = settings.database_path
    dst_dir = settings.backup_dir
    dst_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = dst_dir / f"app-{stamp}.db"
    with sqlite3.connect(str(src)) as s, sqlite3.connect(str(dst)) as d:
        s.backup(d)  # safe online backup of a live database
    # integrity check
    with sqlite3.connect(str(dst)) as d:
        result = d.execute("PRAGMA integrity_check").fetchone()
    if result[0] != "ok":
        dst.unlink(missing_ok=True)
        raise SystemExit(f"Копия не прошла integrity_check: {result[0]}")
    print(f"Копия создана: {dst}")
    prune()
    return dst


def prune() -> None:
    cutoff = time.time() - RETENTION_DAYS * 86400
    removed = 0
    for f in settings.backup_dir.glob("app-*.db"):
        if f.stat().st_mtime < cutoff:
            f.unlink()
            removed += 1
    if removed:
        print(f"Удалено старых копий: {removed}")


def restore(backup_path: str) -> None:
    src = Path(backup_path)
    if not src.exists():
        raise SystemExit(f"Файл не найден: {src}")
    with sqlite3.connect(str(src)) as s:
        if s.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("Копия повреждена, восстановление отменено")
    db = settings.database_path
    if db.exists():
        shutil.copy2(db, str(db) + ".before-restore")
    shutil.copy2(src, db)
    print(f"База восстановлена из {src} (прежняя копия: {db}.before-restore)")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "restore":
        restore(sys.argv[2])
    elif len(sys.argv) > 1 and sys.argv[1] == "prune":
        prune()
    else:
        backup()