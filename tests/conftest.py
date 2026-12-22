"""Shared pytest fixtures using isolated temporary SQLite databases."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import dispose_db, init_db
from backend.main import create_app


@pytest.fixture()
def temp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    db_file = tmp_path / "test_bms.db"
    log_file = tmp_path / "test_bms.log"

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("LOG_FILE", str(log_file))
    monkeypatch.setenv("DASHBOARD_AUTH_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_USERNAME", "admin")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-strong-pass-123")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-hmac-signing-1234567890")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("ENABLE_SIMULATOR", "true")
    monkeypatch.setenv("NTFY_ENABLED", "true")
    monkeypatch.setenv("NTFY_SERVER_URL", "https://ntfy.sh")
    monkeypatch.setenv("NTFY_TOPIC", "test-bms-private-topic-9876")
    monkeypatch.setenv("EMAIL_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "alerts@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-pass-xyz")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "alerts@example.com")
    monkeypatch.setenv("EMAIL_TO", "user@example.com")
    monkeypatch.setenv("GLOBAL_MIN_REQUEST_GAP_SECONDS", "0")

    get_settings.cache_clear()
    dispose_db()
    yield db_file
    dispose_db()
    get_settings.cache_clear()


@pytest.fixture()
def initialized_db(temp_env: Path) -> Path:
    init_db(f"sqlite:///{temp_env.as_posix()}")
    return temp_env


@pytest.fixture()
def client(temp_env: Path) -> Iterator[TestClient]:
    app = create_app()
    with TestClient(app) as tc:
        yield tc


@pytest.fixture()
def auth_client(client: TestClient) -> TestClient:
    resp = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "test-strong-pass-123"},
    )
    assert resp.status_code == 200
    return client
