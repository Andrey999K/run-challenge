"""Telegram integration via Telethon (personal account, read-only).

The worker runs in its own thread with its own asyncio loop so the FastAPI
event loop stays clean. Only the configured forum topic is read. No messages
are ever sent, edited or deleted.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

UTC = timezone.utc


def _flatten_telethon_text(node) -> str:
    """Рекурсивно склеивает текст из TL-структур TextConcat/TextPlain и т.п."""
    if node is None:
        return ""
    texts = getattr(node, "texts", None)
    if isinstance(texts, list):
        return "".join(_flatten_telethon_text(x) for x in texts)
    for attr in ("text", "alt"):
        value = getattr(node, attr, None)
        if isinstance(value, str):
            return value
    return ""


def _rich_message_text(msg) -> str:
    """Текст сообщения нового формата «страница» (rich_message).

    Такие сообщения приходят с пустым msg.message: содержимое лежит в
    блоках PageBlockParagraph / PageBlock* с подписями. Возвращаем
    построчный текст для парсера отчётов.
    """
    rich = getattr(msg, "rich_message", None)
    if rich is None:
        return ""
    lines = []
    for block in getattr(rich, "blocks", None) or []:
        text = _flatten_telethon_text(getattr(block, "text", None))
        if not text:
            caption = getattr(block, "caption", None)
            if caption is not None:
                text = _flatten_telethon_text(getattr(caption, "text", None))
        if text:
            lines.append(text)
    return "\n".join(lines)


def _to_raw(msg) -> dict:
    """Convert a Telethon message to a plain raw dict for SyncService."""
    sender = msg.sender
    text = msg.message or ""
    if not text.strip():
        text = _rich_message_text(msg)
    return {
        "message_id": msg.id,
        "sent_at": (msg.date.astimezone(UTC).isoformat()
                    if msg.date.tzinfo else msg.date.replace(tzinfo=UTC).isoformat()),
        "edit_date": msg.edit_date.astimezone(UTC).isoformat() if msg.edit_date else None,
        "sender_id": msg.sender_id if not getattr(sender, "chat", False) else None,
        "sender_name": getattr(sender, "first_name", "") or "",
        "username": getattr(sender, "username", None) or None,
        "text": text,
    }


class TelegramWorker:
    """Background thread: initial sync + periodic polling + day closing."""

    def __init__(self, app_state, settings):
        self.state = app_state
        self.settings = settings
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.wakeup = threading.Event()
        self.stop_event = threading.Event()
        self.connected = False
        self.last_error: str = ""

    # ------------------------------------------------------------- lifecycle
    def start(self):
        self._thread = threading.Thread(
            target=self._run, name="telegram-worker", daemon=True)
        self._thread.start()

    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except Exception as exc:
            log.exception("telegram worker crashed: %s", exc)
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _main(self):
        from telethon import TelegramClient, errors
        from telethon.sessions import StringSession  # noqa: F401 (unused, kept explicit)

        s = self.settings
        self.state.session_path = s.telegram_session_path
        client = TelegramClient(
            str(s.telegram_session_path), s.api_id, s.api_hash,
            connection_retries=5, request_retries=3,
            flood_sleep_threshold=60)
        try:
            await client.start(phone=lambda: s.phone_number)
            me = await client.get_me()
            log.info("telegram logged in as %s", me.id)
            self.connected = True
            self.last_error = ""
            # отметка старта для публичной страницы: во время первой
            # синхронизации данные не считаем устаревшими
            self.state.db.set_setting(
                "telegram_worker_boot_at", datetime.now(UTC).isoformat())
        except errors.SessionRevokedError:
            self.connected = False
            self.last_error = "сессия Telegram отозвана, нужна повторная авторизация"
            log.error(self.last_error)
            return
        except Exception as exc:
            self.connected = False
            self.last_error = f"ошибка подключения: {exc}"
            log.error(self.last_error)
            return

        await self._initial_sync(client)
        await self._poll_loop(client)

    # ------------------------------------------------------------------ sync
    async def _fetch(self, client, limit: int, offset_date: datetime | None = None,
                     max_id: int | None = None) -> list[dict]:
        from .sync_service import SyncService
        from .config import Settings
        svc = SyncService(self.state.db, self.state.settings)
        messages = []
        topic_id = self.settings.forum_topic_id
        extra = {"reply_to": topic_id} if topic_id > 0 else {}
        try:
            async for msg in client.iter_messages(
                    self.settings.forum_chat_id, limit=limit,
                    offset_date=offset_date, min_id=max_id or 0,
                    reverse=False, **extra):
                messages.append(_to_raw(msg))
        except Exception as exc:
            self.last_error = f"ошибка выборки сообщений: {exc}"
            log.warning(self.last_error)
            raise
        return messages

    async def _initial_sync(self, client):
        """Fetch the whole challenge period once (bounded by configured span)."""
        from datetime import date
        from .sync_service import SyncService
        s = self.state.settings
        svc = SyncService(self.state.db, s)
        ch = self.state.db.query_one("SELECT * FROM challenges ORDER BY id LIMIT 1")
        if not ch:
            return
        start = date.fromisoformat(ch["start_date"])
        start_dt = datetime.combine(
            start, datetime.min.time(), tzinfo=self._tz(ch["timezone"]))
        all_msgs: list[dict] = []
        limit = 200
        # Telethon offset_date отдаёт сообщения СТАРШЕ даты, поэтому тянем
        # newest-first и пагинируем к старому, пока не дойдём до начала челленджа
        offset_date = None
        for _ in range(50):  # safety bound: 50*200 messages
            batch = await self._fetch(client, limit, offset_date=offset_date)
            if not batch:
                break
            all_msgs.extend(batch)
            oldest = datetime.fromisoformat(batch[-1]["sent_at"])
            if oldest <= start_dt or len(batch) < limit:
                break
            offset_date = oldest
        # отбрасываем сообщения старше начала челленджа
        all_msgs = [m for m in all_msgs
                    if datetime.fromisoformat(m["sent_at"]) >= start_dt]
        try:
            svc.sync(all_msgs, sync_type="initial", authoritative=True,
                     period_from=datetime.combine(start, datetime.min.time(),
                                                 tzinfo=UTC).isoformat())
        except Exception as exc:
            log.error("initial sync failed: %s", exc)
            self.last_error = str(exc)

    @staticmethod
    def _tz(name: str):
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)

    async def _poll_loop(self, client):
        from telethon import errors
        from .sync_service import SyncService
        s = self.state.settings
        svc = SyncService(self.state.db, s)
        consecutive_errors = 0
        while not self.stop_event.is_set():
            # pause/resume flag controlled from the admin panel
            paused = self.state.db.get_setting("sync_paused", "0") == "1"
            if paused:
                await self._sleep(5)
                continue
            # close finished days first
            try:
                closed = svc.close_passed_days()
                if closed:
                    log.info("closed days: %s", closed)
            except Exception as exc:
                log.warning("day closing failed: %s", exc)

            try:
                # recent window: today + yesterday in challenge tz
                ch = self.state.db.query_one(
                    "SELECT timezone FROM challenges ORDER BY id LIMIT 1")
                tz = self._tz(ch["timezone"] if ch else s.challenge_tz)
                since = datetime.now(tz) - timedelta(days=2)
                batch = await self._fetch(client, 500, offset_date=None)
                batch = [m for m in batch
                         if datetime.fromisoformat(m["sent_at"]) >= since.astimezone(UTC)]
                period_from = since.isoformat()
                svc.sync(batch, sync_type="periodic", authoritative=True,
                         period_from=period_from)
                consecutive_errors = 0
                self.last_error = ""
                self.connected = True
            except errors.FloodWaitError as exc:
                consecutive_errors += 1
                self.last_error = f"лимит Telegram API, ждём {exc.seconds} c"
                log.warning(self.last_error)
                await self._sleep(min(exc.seconds, 600))
                continue
            except Exception as exc:
                consecutive_errors += 1
                self.last_error = f"ошибка синхронизации: {exc}"
                log.warning(self.last_error, exc_info=True)
                # exponential backoff, capped at 10 minutes
                await self._sleep(min(60 * (2 ** min(consecutive_errors, 4)), 600))
                continue

            # wait for interval or manual wakeup
            try:
                await asyncio.wait_for(
                    self._loop.run_in_executor(None, self.wakeup.wait),
                    timeout=s.sync_interval_seconds)
            except asyncio.TimeoutError:
                pass
            self.wakeup.clear()

    async def _sleep(self, seconds: int):
        await asyncio.sleep(seconds)

    def request_sync(self):
        """Ask the worker to sync immediately."""
        self.wakeup.set()

    def shutdown(self):
        self.stop_event.set()
        self.wakeup.set()