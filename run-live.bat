@echo off
rem Боевой запуск: использует .env (API_ID, API_HASH, PHONE_NUMBER,
rem FORUM_CHAT_ID, FORUM_TOPIC_ID, даты челленджа).
rem Первый раз заполните .env и выполните scripts\telegram_login.py.
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
    echo Сначала создайте venv: python -m venv .venv ^&^& .venv\Scripts\python -m pip install -r requirements.txt
    pause
    exit /b 1
)
if not exist ".env" (
    echo Нет файла .env.
    echo.
    echo Выполните в этой папке:
    echo   1. copy .env.example .env
    echo   2. Заполните .env: SECRET_KEY, CHALLENGE_START/END,
    echo      API_ID, API_HASH, PHONE_NUMBER, FORUM_CHAT_ID, FORUM_TOPIC_ID
    echo   3. .venv\Scripts\python scripts\telegram_login.py
    echo   4. .venv\Scripts\python scripts\create_admin.py admin
    echo   5. run-live.bat
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8091 --no-use-colors
pause