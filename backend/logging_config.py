"""Structured logging with secret redaction and in-memory log tail buffer."""

from __future__ import annotations

import logging
import re
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

_SENSITIVE_PATTERNS = [
    re.compile(r"(Bearer\s+)[^\s,;\"']+", re.IGNORECASE),
    re.compile(r"(password[\"']?\s*[:=]\s*[\"']?)[^\s,;\"']+", re.IGNORECASE),
    re.compile(r"(token[\"']?\s*[:=]\s*[\"']?)[^\s,;\"']+", re.IGNORECASE),
    re.compile(r"(secret[\"']?\s*[:=]\s*[\"']?)[^\s,;\"']+", re.IGNORECASE),
    re.compile(r"(Authorization:\s*Bearer\s+)[^\s]+", re.IGNORECASE),
]

_LOG_BUFFER: deque[dict[str, Any]] = deque(maxlen=400)


class SecretRedactionFilter(logging.Filter):
    """Masks sensitive tokens/passwords before log lines hit disk or memory."""

    def __init__(self, extra_secrets: list[str] | None = None) -> None:
        super().__init__()
        self._extra_secrets = [s for s in (extra_secrets or []) if s and len(s) >= 6]

    def _redact(self, text: str) -> str:
        result = text
        for pattern in _SENSITIVE_PATTERNS:
            result = pattern.sub(r"\1***REDACTED***", result)
        for secret in self._extra_secrets:
            if secret in result:
                result = result.replace(secret, "***REDACTED***")
        return result

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = self._redact(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


class InMemoryRingHandler(logging.Handler):
    """Keeps the latest log records in memory for the dashboard Logs panel."""

    def __init__(self, tz_name: str = "Asia/Kolkata") -> None:
        super().__init__()
        try:
            self._tz = ZoneInfo(tz_name)
        except Exception:
            self._tz = ZoneInfo("UTC")

    def emit(self, record: logging.LogRecord) -> None:
        try:
            ts = datetime.fromtimestamp(record.created, tz=self._tz).isoformat()
            _LOG_BUFFER.append(
                {
                    "timestamp": ts,
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                }
            )
        except Exception:
            pass


def get_recent_logs(limit: int = 150, level: str | None = None) -> list[dict[str, Any]]:
    """Return newest-first recent log entries."""
    items = list(_LOG_BUFFER)
    if level:
        lvl = level.upper()
        items = [x for x in items if x["level"] == lvl]
    return list(reversed(items[-limit:]))


def configure_logging(
    log_file: str,
    level: str = "INFO",
    tz_name: str = "Asia/Kolkata",
    extra_secrets: list[str] | None = None,
) -> None:
    """Configure root logger with console, rotating file, and in-memory handlers."""
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    log_level = getattr(logging, level.upper(), logging.INFO)
    redactor = SecretRedactionFilter(extra_secrets=extra_secrets)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(log_level)
    root.handlers.clear()

    console = logging.StreamHandler()
    console.setLevel(log_level)
    console.setFormatter(formatter)
    console.addFilter(redactor)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)
    root.addHandler(file_handler)

    ring_handler = InMemoryRingHandler(tz_name=tz_name)
    ring_handler.setLevel(log_level)
    ring_handler.addFilter(redactor)
    root.addHandler(ring_handler)

    # Reduce noise from verbose dependencies
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("apscheduler.executors.default").setLevel(logging.WARNING)
