"""Первоначальная авторизация в Telegram (личный аккаунт).

Запуск:  python scripts/telegram_login.py
Скрипт запросит код подтверждения и, при необходимости, пароль 2FA,
затем сохранит постоянную сессию в файл из TELEGRAM_SESSION_PATH (.env).
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402


async def main():
    if not settings.api_id or not settings.api_hash:
        print("Ошибка: укажите API_ID и API_HASH в .env (получите на my.telegram.org)")
        sys.exit(1)
    from telethon import TelegramClient
    session_path = settings.telegram_session_path
    session_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import os
        os.chmod(session_path, 0o600)
    except Exception:
        pass
    client = TelegramClient(str(session_path), settings.api_id, settings.api_hash)
    phone = settings.phone_number or input("Номер телефона (+7...): ").strip()
    await client.start(phone=lambda _: phone)
    me = await client.get_me()
    print(f"Успешно. Вошли как {me.first_name or ''} {me.last_name or ''} "
          f"(id={me.id}). Сессия сохранена: {session_path}")
    print("Файл сессии конфиденциален — не коммитьте его и не публикуйте.")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())