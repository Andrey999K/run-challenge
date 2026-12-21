#!/usr/bin/env bash
# Обновление Running Challenge на сервере. Запускать от root:
#   sudo bash /opt/running-challenge/repo/deploy/update.sh
set -e

REPO=/opt/running-challenge/repo
VENV=/opt/running-challenge/venv
APP_USER=running-challenge

cd "$REPO"
git config --global --add safe.directory "$REPO" 2>/dev/null || true

echo "== git pull =="
if ! sudo -u "$APP_USER" git pull; then
    echo "!! git pull не удался. Посмотри вывод выше:"
    echo "!! если локальные изменения — git -C $REPO diff, потом отбрось/сохрани и повтори."
    exit 1
fi

echo "== pip install =="
"$VENV/bin/pip" install -r requirements.txt

echo "== restart =="
systemctl restart running-challenge
sleep 3

echo "== status =="
systemctl status running-challenge | grep -E "Active|Memory" || true

echo "== journal (последние 10) =="
journalctl -u running-challenge -n 10 --no-pager

echo "== api =="
curl -s http://127.0.0.1:8091/api/stats | head -c 150; echo

echo "== site =="
curl -sk -o /dev/null -w "https: %{http_code}\n" https://run-challenge.duckdns.org/ || true

echo "== готово. В браузере обнови с Ctrl+Shift+R =="
