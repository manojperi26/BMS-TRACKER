"""Deterministic notification deduplication persisted in SQLite."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.db_models import NotificationHistory


def _norm(val: str) -> str:
    return " ".join((val or "").strip().lower().split())


def compute_event_key(
    watch_id: int,
    movie_name: str,
    theatre_name: str,
    screen_number: str,
    show_date: str,
    showtime: str,
    availability_type: str,
    verified_seats: list[str] | None = None,
    reopen_cycle: int = 0,
    extra_tag: str = "",
) -> str:
    """Compute a stable SHA-256 deduplication key for an availability event.

    Including `reopen_cycle` ensures that:
    - Repeated checks with identical availability produce the SAME key (suppressed).
    - A genuine SOLD_OUT -> AVAILABLE reopening increments `reopen_cycle`,
      producing a NEW key so the user is notified again.
    - Changing verified matching seats produces a NEW key.
    """
    sorted_seats = sorted({s.strip().upper() for s in (verified_seats or []) if s.strip()})
    payload = {
        "watch_id": int(watch_id),
        "movie": _norm(movie_name),
        "theatre": _norm(theatre_name),
        "screen": _norm(screen_number),
        "date": _norm(show_date),
        "showtime": _norm(showtime),
        "type": _norm(availability_type),
        "seats": sorted_seats,
        "reopen_cycle": int(reopen_cycle),
        "extra": _norm(extra_tag),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_duplicate_notification(session: Session, event_key: str, channel: str) -> bool:
    """Return True if a successful notification with (event_key, channel) already exists."""
    stmt = select(NotificationHistory.id).where(
        NotificationHistory.event_key == event_key,
        NotificationHistory.channel == channel,
        NotificationHistory.status == "SENT",
    )
    return session.execute(stmt).first() is not None
