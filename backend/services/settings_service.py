"""DB-backed settings merged cleanly over .env defaults with secret masking."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.db_models import AppSetting

MASKED_SECRET = "********"

_EDITABLE_KEYS: dict[str, tuple[str, bool]] = {
    # key: (type, is_secret)
    "default_interval_seconds": ("int", False),
    "timezone": ("str", False),
    "fetch_mode": ("str", False),
    "ntfy_enabled": ("bool", False),
    "ntfy_server_url": ("str", False),
    "ntfy_topic": ("str", False),
    "ntfy_priority": ("int", False),
    "ntfy_token": ("str", True),
    "email_enabled": ("bool", False),
    "smtp_host": ("str", False),
    "smtp_port": ("int", False),
    "smtp_username": ("str", False),
    "smtp_password": ("str", True),
    "smtp_from_email": ("str", False),
    "smtp_use_tls": ("bool", False),
    "smtp_use_ssl": ("bool", False),
    "email_to": ("str", False),
}


def _cast_value(raw: str, typ: str) -> Any:
    if typ == "bool":
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if typ == "int":
        return int(raw)
    return str(raw)


def _serialize_value(val: Any, typ: str) -> str:
    if typ == "bool":
        return "true" if bool(val) else "false"
    return str(val)


def get_effective_settings(session: Session) -> dict[str, Any]:
    """Merge environment defaults with persisted SQLite overrides."""
    env = get_settings()
    values: dict[str, Any] = {
        key: getattr(env, key) for key in _EDITABLE_KEYS
    }
    rows = session.query(AppSetting).all()
    for row in rows:
        meta = _EDITABLE_KEYS.get(row.key)
        if not meta:
            continue
        typ, _ = meta
        try:
            values[row.key] = _cast_value(row.value, typ)
        except Exception:
            continue
    return values


def get_public_settings(session: Session) -> dict[str, Any]:
    """Return effective settings with secrets masked for the web dashboard API."""
    eff = get_effective_settings(session)
    out: dict[str, Any] = {}
    for key, (_, is_secret) in _EDITABLE_KEYS.items():
        val = eff.get(key)
        if is_secret:
            out[key] = MASKED_SECRET if val else ""
            out[f"{key}_configured"] = bool(val)
        else:
            out[key] = val
    return out


def update_settings(session: Session, updates: dict[str, Any]) -> dict[str, Any]:
    """Persist setting overrides into SQLite, ignoring masked placeholder writes."""
    for key, val in updates.items():
        if val is None or key not in _EDITABLE_KEYS:
            continue
        typ, is_secret = _EDITABLE_KEYS[key]
        if is_secret and isinstance(val, str) and val.strip() == MASKED_SECRET:
            continue
        serialized = _serialize_value(val, typ)
        existing = session.get(AppSetting, key)
        if existing:
            existing.value = serialized
            existing.is_secret = is_secret
        else:
            session.add(AppSetting(key=key, value=serialized, is_secret=is_secret))
    session.flush()
    return get_public_settings(session)
