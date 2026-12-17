# Развёртывание на сервере (Ubuntu/Debian)

Инструкция для сервера, на котором **уже работает другое приложение**.
Главное правило: ничего не перезаписывать и не останавливать. Приложение
ставится в отдельного пользователя, отдельный venv, отдельный порт,
слушает только `127.0.0.1`.

Везде ниже внутренний порт — **8091** (сначала проверьте, что он свободен).

## 1. Подключение по SSH

```bash
ssh user@server
```

## 2. Проверка существующих сервисов

```bash
systemctl list-units --type=service --state=running | head -30
ss -tlnp | sort -t: -k2 -n        # какие порты заняты
```

Ничего из списка не трогаем.

## 3. Свободен ли порт 8091

```bash
ss -tlnp | grep -w ':8091' || echo "порт 8091 свободен"
```

Если занят — выберите другой (например 8092) и используйте его во всех
командах ниже.

## 4. Проверка памяти

```bash
free -h                            # сколько свободно
```

Приложению нужно порядка 100–150 МБ. Если свободно меньше ~300 МБ — сначала
разберитесь с текущим потреблением.

## 5. Свободное место на диске

```bash
df -h /
```

## 6. Версия Python

```bash
python3 --version    # нужен 3.11+
```

**Не меняйте системную версию Python** — используется собственный venv.

## 7. Системный пользователь

```bash
sudo useradd --system --create-home --home-dir /opt/running-challenge \
  --shell /usr/sbin/nologin running-challenge
```

## 8. Директория проекта

```bash
sudo mkdir -p /opt/running-challenge
sudo chown running-challenge:running-challenge /opt/running-challenge
```

## 9. Загрузка проекта

Вариант A — git:

```bash
sudo -u running-challenge git clone <URL-репозитория> /opt/running-challenge/repo
```

Вариант B — scp с локальной машины (репозиторий должен быть уже на нём):

```bash
scp -r ./run-challenge user@server:/tmp/running-challenge
sudo mv /tmp/running-challenge /opt/running-challenge/repo
sudo chown -R running-challenge:running-challenge /opt/running-challenge
```

## 10. Виртуальное окружение

```bash
sudo -u running-challenge python3 -m venv /opt/running-challenge/venv
```

## 11. Зависимости (только в venv, не глобально)

```bash
sudo -u running-challenge /opt/running-challenge/venv/bin/pip install \
  -r /opt/running-challenge/repo/requirements.txt
```

## 12. Настройка .env

```bash
sudo -u running-challenge cp /opt/running-challenge/repo/.env.example \
  /opt/running-challenge/repo/.env
sudo -u running-challenge nano /opt/running-challenge/repo/.env
sudo -u running-challenge chmod 600 /opt/running-challenge/repo/.env
```

Заполните: `SECRET_KEY`, даты и названия челленджа, часовой пояс.
Сгенерируйте ключ:

```bash
/opt/running-challenge/venv/bin/python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 13. API_ID и API_HASH

Откройте [my.telegram.org](https://my.telegram.org) → *API development tools* →
создайте приложение. `API_ID` — число, `API_HASH` — строка. Впишите в `.env`.
Там же укажите `PHONE_NUMBER` в формате `+7...`.

## 14. Первоначальная авторизация в Telegram

```bash
sudo -u running-challenge bash -c 'cd /opt/running-challenge/repo && \
  /opt/running-challenge/venv/bin/python scripts/telegram_login.py'
```

Введите код подтверждения (и пароль 2FA, если установлен). Сессия сохранится
в `TELEGRAM_SESSION_PATH`. Ограничьте доступ к файлу:

```bash
sudo -u running-challenge chmod 600 /opt/running-challenge/data/telegram.session*
```

## 15. Поиск ID форума и темы

```bash
sudo -u running-challenge bash -c 'cd /opt/running-challenge/repo && \
  /opt/running-challenge/venv/bin/python scripts/list_telegram_topics.py'
```

Найдите форум «Мотивейтед» и тему «Челленджи», впишите `FORUM_CHAT_ID`
и `FORUM_TOPIC_ID` в `.env`.

## 16. База данных

Создаётся автоматически при первом запуске. Вручную ничего делать не нужно.

## 17. Учётная запись администратора

```bash
sudo -u running-challenge bash -c 'cd /opt/running-challenge/repo && \
  /opt/running-challenge/venv/bin/python scripts/create_admin.py admin'
```

Стандартного пароля нет — задайте надёжный пароль (Argon2id-хеш хранится в БД).

## 18. Первый ручной запуск

```bash
sudo -u running-challenge bash -c 'cd /opt/running-challenge/repo && \
  /opt/running-challenge/venv/bin/python -m uvicorn app.main:app \
  --host 127.0.0.1 --port 8091'
```

## 19. Проверка работы

В другом терминале:

```bash
curl -s http://127.0.0.1:8091/api/stats | head -c 300
```

Должен вернуться JSON. Остановите ручной запуск (Ctrl+C).

## 20. systemd

```bash
sudo cp /opt/running-challenge/repo/deploy/running-challenge.service \
  /etc/systemd/system/running-challenge.service
sudo systemctl daemon-reload
sudo systemctl enable --now running-challenge
```

`enable` — автозапуск после перезагрузки сервера (п. 21).

## 22. Nginx virtual host (опционально)

**Не перезаписывайте существующие конфиги.** Сначала резервная копия и
проверка:

```bash
sudo mkdir -p /etc/nginx/sites-available /etc/nginx/sites-enabled
sudo cp /opt/running-challenge/repo/deploy/nginx.conf.example \
  /etc/nginx/sites-available/running-challenge
sudo nano /etc/nginx/sites-available/running-challenge   # замените domain
sudo nginx -t          # ОБЯЗАТЕЛЬНО: проверка перед применением
sudo ln -s /etc/nginx/sites-available/running-challenge \
  /etc/nginx/sites-enabled/running-challenge
sudo systemctl reload nginx     # reload, а не restart
```

Приложение слушает только 127.0.0.1 — наружу порт 8091 не открывается.

## 23. HTTPS

```bash
sudo apt install certbot python3-certbot-nginx
sudo certbot --nginx -d challenge.example.com
```

Certbot сам добавит `listen 443 ssl` в ваш vhost. При HTTPS cookie сессии
автоматически получают флаг `Secure`.

**Важно:** в исходном конфиге 80-блок должен проксировать на приложение
(как в `deploy/nginx.conf.example`), а не делать `return 301 https://...`.
Иначе certbot скопирует этот редирект в 443-блок и получится петля
(`ERR_TOO_MANY_REDIRECTS`). Редирект http→https certbot добавит сам,
если при запуске выбрать опцию «Redirect».

## 24. Логи

```bash
journalctl -u running-challenge -f          # в реальном времени
journalctl -u running-challenge --since today | tail -50
```

## 25. Резервные копии

```bash
# вручную
sudo -u running-challenge /opt/running-challenge/venv/bin/python \
  /opt/running-challenge/repo/scripts/backup.py
# восстановить
sudo -u running-challenge /opt/running-challenge/venv/bin/python \
  /opt/running-challenge/repo/scripts/backup.py restore /opt/running-challenge/repo/backups/app-XXXX.db
```

Копии создаются через безопасный SQLite Backup API, хранятся 14 дней,
проверяются `PRAGMA integrity_check`. Каталог `backups/` держите закрытым
от веб-сервера; Telegram-сессию в бэкапы не включаем.

Ежедневная копия по cron:

```bash
sudo crontab -u running-challenge -e
# строка:
15 3 * * * /opt/running-challenge/venv/bin/python /opt/running-challenge/repo/scripts/backup.py >> /opt/running-challenge/backups/cron.log 2>&1
```

## 26. Обновление приложения

```bash
sudo systemctl stop running-challenge
sudo -u running-challenge bash -c 'cd /opt/running-challenge/repo && \
  git pull && venv/bin/pip install -r requirements.txt'
sudo systemctl start running-challenge
```

## 27. Восстановление после сбоя

```bash
sudo systemctl status running-challenge
journalctl -u running-challenge -n 100 --no-pager
# при повреждении БД:
sudo -u running-challenge .../scripts/backup.py restore <свежая копия>
sudo systemctl restart running-challenge
```

## 28. Удаление приложения

Ничего общего не затрагивается:

```bash
sudo systemctl disable --now running-challenge
sudo rm /etc/systemd/system/running-challenge.service
sudo rm -f /etc/nginx/sites-enabled/running-challenge
sudo nginx -t && sudo systemctl reload nginx
sudo userdel -r running-challenge     # удалит и /opt/running-challenge
```

## Проверка потребления ресурсов

После запуска измерьте фактические RAM/CPU (не обещаем цифры — измеряйте):

```bash
systemctl status running-challenge | grep Memory
ps -o pid,pcpu,pmem,rss,cmd -C python
top -p $(systemctl show -p MainPID --value running-challenge)
```

Ориентир ТЗ — 100–150 МБ RSS при небольшом объёме данных; при заметном
превышении проверьте, нет ли параллельных запусков и включён ли WAL.

## Локальный запуск (Windows / Linux)

См. README.md, раздел «Быстрый старт». На Windows используйте
`.venv\Scripts\python`, на Linux — `.venv/bin/python`.