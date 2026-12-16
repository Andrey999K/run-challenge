"""Список форумов и их тем для поиска FORUM_CHAT_ID и FORUM_TOPIC_ID.

Запуск:  python scripts/list_telegram_topics.py
Выводит чаты-форумы, а затем топик каждого форума с его message_thread_id.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import settings  # noqa: E402


async def main():
    if not settings.api_id or not settings.api_hash:
        print("Ошибка: укажите API_ID и API_HASH в .env")
        sys.exit(1)
    from telethon import TelegramClient
    client = TelegramClient(str(settings.telegram_session_path),
                            settings.api_id, settings.api_hash)
    await client.start(phone=lambda: settings.phone_number)
    async for dlg in client.iter_dialogs():
        entity = dlg.entity
        if getattr(entity, "forum", False):
            print(f"\nФорум: {dlg.title}  ->  FORUM_CHAT_ID={entity.id}")
            try:
                from telethon.tl.functions.messages import GetForumTopicsRequest
                offset_topic = 0
                while True:
                    res = await client(GetForumTopicsRequest(
                        entity, offset_date=None, offset_id=0,
                        offset_topic=offset_topic, limit=100))
                    topics = res.topics or []
                    if not topics:
                        break
                    for topic in topics:
                        print(f"  Топик: {topic.title}  ->  FORUM_TOPIC_ID={topic.id}")
                    if len(topics) < 100:
                        break
                    offset_topic = topics[-1].id
            except Exception as exc:
                print(f"  (не удалось получить топики: {exc})")
    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())