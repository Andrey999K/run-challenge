# Running Challenge — учёт результатов бегового челленджа из Telegram

Однопроцессное веб-приложение для автоматического сбора результатов спортивного
челленджа из темы Telegram-форума (личный аккаунт через Telethon), парсинга
отчётов регулярными выражениями и отображения статистики в браузере.

Рассчитано на слабый сервер и 5–30 пользователей: один процесс Uvicorn,
один воркер Telegram, SQLite (WAL), никакой внешней БД и очередей.

## Возможности

- Чтение только указанной темы форума; сообщения не отправляются и не изменяются.
- Умный парсинг: команды («Жёлтые»/«Чёрные» с синонимами, «ё»/«ë», эмодзи,
  словоформы), даты (разные разделители, переходы месяцев и годов),
  дистанции (точка/запятая, `км`/`km`). Дистанции хранятся целым числом метров.
- Автоисправление даты и номера дня, если участник повторил вчерашнюю шапку,
  уже имеет корректный отчёт за указанную дату и отправил новый отчёт до
  окончания следующего отчётного дня. Полностью одинаковые сообщения
  требуют проверки. Исправления видны в журнале действий администратора.
- Обработка редактирования (замена, а не суммирование), удаления (восстановление
  предыдущего отчёта), повторной отправки (учитывается последнее сообщение).
- Ручные корректировки в админ-панели с абсолютным приоритетом над автосинхронизацией.
- Защита закрытых дней от автоматических изменений + предупреждения администратору.
- Публичная таблица (закреплённые шапка/колонки, сортировка, фильтры, поиск, CSV),
  карточки команд, светлая и тёмная темы.
- Админ-панель: синхронизация, редактирование ячеек, участники (слияние дублей,
  архив), команды и синонимы, ошибки парсинга, журналы, состояние системы.
- Демо-режим (`DEMO_MODE=1`) — проверка интерфейса без Telegram.

## Быстрый старт (локально)

**Демо — одна команда** (двойной клик по `run.bat` или из терминала):

```bat
run.bat
```

Откройте http://127.0.0.1:8091 (админка: `/admin/login`, логин `admin`,
пароль `demo12345`). Ничего настраивать не нужно.

Первый раз на новой машине (создать venv с зависимостями):

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # Linux
```

Боевой режим — `run-live.bat` после заполнения `.env` и входа в Telegram:

```bat
copy .env.example .env        :: заполните SECRET_KEY, даты, API_ID и т.д.
.venv/Scripts/python scripts/telegram_login.py
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8091
```

Без готового venv вручную:

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # Linux
cp .env.example .env        # заполните SECRET_KEY и параметры челленджа
.venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8091
```

Подключение реального Telegram:

```bash
.venv/Scripts/python scripts/telegram_login.py          # API_ID/API_HASH/телефон
.venv/Scripts/python scripts/list_telegram_topics.py    # ID форума и темы
.venv/Scripts/python scripts/create_admin.py admin      # администратор
```

Тесты: `.venv/Scripts/python -m pytest tests/ -q`.

Подробная инструкция по серверу — [DEPLOYMENT.md](DEPLOYMENT.md).

## Структура

```text
app/            FastAPI: config, database, parser, sync_service, statistics,
                auth, telegram_client, bootstrap, demo, routes/, templates/, static/
scripts/        telegram_login, list_telegram_topics, create_admin, backup
tests/          pytest: парсер, сценарии синхронизации, доступ к админке
deploy/         systemd unit, пример nginx vhost
data/           SQLite и Telegram-сессия (в git не попадает)
backups/        резервные копии (вне доступа веб-сервера)
```

## Безопасность

Пароли — Argon2id; сессии — подписанные HttpOnly/SameSite cookie; CSRF-токен;
parameterized SQL; ограничение попыток входа. Секреты — только в `.env`.
Файл Telegram-сессии строго конфиденциален: не коммитьте, не отдавайте через
веб-сервер, не включайте в незащищённые бэкапы.
