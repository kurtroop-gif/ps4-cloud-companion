
import pytest
from fastapi.testclient import TestClient

from server.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "")
    monkeypatch.setenv("BETA_DONATE_MODE", "false")
    for price in ("PRO_STARS_30D", "PRO_STARS_365D", "PRO_STARS_LIFETIME"):
        monkeypatch.setenv(price, "0")
    monkeypatch.setenv("ALLOW_HTTP_RESTORE", "false")
    monkeypatch.setenv("DASHBOARD_BASE_URL", "https://companion.test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "db.sqlite"))
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path / "storage"))
    monkeypatch.setenv("TITLE_REGIONS_URL", "")
    monkeypatch.setenv("CHEATS_URL", "")
    monkeypatch.setenv("ADMIN_TELEGRAM_IDS", "42")
    monkeypatch.setenv("ADMIN_CONTACT", "@support_fixture")
    with TestClient(app, base_url="https://companion.test") as instance:
        app.state.file_limits.limit = 100  # Functional scenarios can upload many versions at once.
        yield instance
