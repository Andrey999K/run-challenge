"""_to_raw должен извлекать текст из сообщений нового формата «страница»
(rich_message): у них msg.message пустой, а контент лежит в блоках."""
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.telegram_client import _to_raw  # noqa: E402


def _fake_msg(message="", rich_message=None, mid=1):
    return SimpleNamespace(
        id=mid,
        date=datetime(2026, 12, 20, 17, 18, tzinfo=timezone.utc),
        edit_date=None,
        sender_id=42,
        sender=SimpleNamespace(chat=False, first_name="Иван", username=None),
        message=message,
        rich_message=rich_message,
    )


def test_plain_message_unchanged():
    text = "Команда Чёрных\nДень 7, 20 декабря\nИтого: 20км"
    assert _to_raw(_fake_msg(text))["text"] == text


def test_rich_message_text_extracted():
    # псевдо-TL-структуры как у Telethon: TextConcat из TextPlain + TextCustomEmoji
    plain = lambda s: SimpleNamespace(text=s)  # noqa: E731
    emoji = SimpleNamespace(alt="🐈")
    rich = SimpleNamespace(blocks=[
        SimpleNamespace(text=SimpleNamespace(
            texts=[plain("Команда: Жёлтые "), emoji])),
        SimpleNamespace(text=plain("День 7: 20.12.26")),
        SimpleNamespace(text=plain("Итого: 3.48 км")),
        SimpleNamespace(caption=SimpleNamespace(text=SimpleNamespace())),
    ])
    raw = _to_raw(_fake_msg(message="", rich_message=rich))
    assert raw["text"] == "Команда: Жёлтые 🐈\nДень 7: 20.12.26\nИтого: 3.48 км"


def test_regular_message_with_caption_wins_over_rich():
    # если обычное поле заполнено, rich_message игнорируется
    rich = SimpleNamespace(blocks=[SimpleNamespace(text=SimpleNamespace(text="X"))])
    raw = _to_raw(_fake_msg(message="Итого: 5 км", rich_message=rich))
    assert raw["text"] == "Итого: 5 км"