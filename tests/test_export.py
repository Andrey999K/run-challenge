"""XLSX export tests (FastAPI TestClient, demo data)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).resolve().parent.parent)
    import app.config as config_mod
    s = config_mod.load_settings()
    s.secret_key = "test"
    s.demo_mode = True
    s.database_path = tmp_path / "demo.db"
    monkeypatch.setattr(config_mod, "settings", s)
    import importlib
    import app.main
    importlib.reload(app.main)
    from starlette.testclient import TestClient
    with TestClient(app.main.app) as c:  # startup seeds demo data
        yield c


def test_export_xlsx(client):
    r = client.get("/api/export.xlsx")
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    assert "spreadsheetml" in r.headers["content-type"]
    assert "challenge.xlsx" in r.headers["content-disposition"]

    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Статистика по участникам", "Статистика по командам",
                             "Список участников", "Команды"]

    ws = wb["Статистика по участникам"]
    assert ws.cell(1, 1).value == "Участник"
    assert ws.cell(1, 3).value == "Общая дистанция"
    assert ws.cell(2, 3).value.startswith("=SUM(")
    # значения дней — числа, а не строки с точкой
    numeric = [ws.cell(i, 4).value for i in range(2, ws.max_row + 1)]
    assert any(isinstance(v, (int, float)) for v in numeric)

    ws2 = wb["Статистика по командам"]
    assert ws2.cell(2, 3).value.startswith("=IF(")
    assert ws2.cell(2, 4).value is not None  # сумма по первому дню

    ws3 = wb["Список участников"]
    totals = [ws3.cell(i, 3).value for i in range(2, ws3.max_row + 1)]
    assert totals == sorted(totals, reverse=True)
