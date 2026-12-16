@echo off
rem Запуск в ДЕМО-режиме одной командой: демонстрационные данные, без Telegram.
rem После запуска откройте http://127.0.0.1:8091
rem (админка /admin/login, логин admin, пароль demo12345)
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
    echo Сначала создайте venv: python -m venv .venv ^&^& .venv\Scripts\python -m pip install -r requirements.txt
    pause
    exit /b 1
)
set DEMO_MODE=1
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8091 --no-use-colors
pause