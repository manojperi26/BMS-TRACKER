"""Application configuration loaded from environment variables."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Typed application settings with safe defaults and env variable binding."""

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # App & Server
    app_name: str = "BookMyShow Monitor"
    app_env: str = "production"
    host: str = "0.0.0.0"
    port: int = 8000
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"

    # Storage
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'bms_monitor.db').as_posix()}"
    log_file: str = str(BASE_DIR / "data" / "monitor.log")

    # Security & Dashboard Auth
    secret_key: str = Field(default="")
    dashboard_auth_enabled: bool = True
    dashboard_username: str = "admin"
    dashboard_password: str = Field(default="")
    session_ttl_hours: int = 24
    cookie_secure: bool = False

    # Monitoring
    default_interval_seconds: int = 120
    min_interval_seconds: int = 30
    max_interval_seconds: int = 3600
    request_timeout_seconds: int = 20
    fetch_mode: Literal["auto", "httpx", "playwright"] = "auto"
    playwright_enabled: bool = True
    playwright_headless: bool = True
    global_min_request_gap_SECONDS: float = Field(default=5.0, alias="GLOBAL_MIN_REQUEST_GAP_SECONDS")
    enable_simulator: bool = True
    scheduler_enabled: bool = True

    # ntfy Push Notifications
    ntfy_enabled: bool = False
    ntfy_server_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_priority: int = 5
    ntfy_token: str = ""

    # SMTP Email Notifications
    email_enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    email_to: str = ""

    # Runtime-generated secrets if env values are omitted
    _ephemeral_secret: str = ""
    _ephemeral_password: str = ""

    def effective_secret_key(self) -> str:
        val = (self.secret_key or "").strip()
        if not val or val.startswith("replace-with-"):
            if not self._ephemeral_secret:
                object.__setattr__(self, "_ephemeral_secret", secrets.token_urlsafe(48))
            return self._ephemeral_secret
        return val

    def effective_dashboard_password(self) -> tuple[str, bool]:
        """Returns (password, is_ephemeral)."""
        val = (self.dashboard_password or "").strip()
        if not val or val.startswith("replace-with-"):
            if not self._ephemeral_password:
                object.__setattr__(self, "_ephemeral_password", secrets.token_urlsafe(16))
            return self._ephemeral_password, True
        return val, False

    @property
    def min_request_gap(self) -> float:
        return max(0.0, float(self.global_min_request_gap_SECONDS))

    def ensure_dirs(self) -> None:
        """Ensure data and log directories exist."""
        log_path = Path(self.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.database_url.startswith("sqlite:///"):
            db_path_str = self.database_url.replace("sqlite:///", "", 1)
            if db_path_str and db_path_str != ":memory:":
                Path(db_path_str).parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
