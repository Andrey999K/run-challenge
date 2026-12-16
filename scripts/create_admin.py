"""Создание учётной записи администратора.

Запуск:  python scripts/create_admin.py [логин]
Пароль запрашивается интерактивно (дважды). Стандартного пароля нет.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import create_admin  # noqa: E402
from app.bootstrap import build_app_state  # noqa: E402


def main():
    username = sys.argv[1] if len(sys.argv) > 1 else input("Логин администратора: ").strip()
    p1 = getpass.getpass("Пароль: ")
    p2 = getpass.getpass("Пароль ещё раз: ")
    if p1 != p2 or len(p1) < 8:
        print("Пароли не совпадают или короче 8 символов.")
        sys.exit(1)
    state = build_app_state()
    if create_admin(state.db, username, p1):
        print(f"Администратор «{username}» создан.")
    else:
        print(f"Администратор «{username}» уже существует.")


if __name__ == "__main__":
    main()