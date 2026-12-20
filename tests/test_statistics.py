"""Свежесть данных для публичной страницы: предупреждение «данные устарели»
не должно появляться сразу после старта воркера, пока идёт первая синхронизация."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.statistics import build_stats  # noqa: E402


def test_fresh_boot_suppresses_stale_warning(env):
    # ни одного успешного синка (как сразу после перезапуска приложения),
    # но воркер только что подключился -> данные считаются свежими
    env["db"].set_setting("telegram_worker_boot_at",
                          datetime.now(timezone.utc).isoformat())
    stats = build_stats(env["db"], "Europe/Moscow")
    assert stats["last_sync_at"] is not None


def test_stale_without_sync_and_boot(env):
    # нет ни синков, ни старта воркера -> честно None (фронт покажет предупреждение)
    stats = build_stats(env["db"], "Europe/Moscow")
    assert stats["last_sync_at"] is None