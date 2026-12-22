"""Watchlist CRUD, URL inspection, and serialization helpers."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from backend.models.db_models import Watch
from backend.models.schemas import WatchCreate, WatchUpdate
from backend.monitors.url_parser import choose_action_url, parse_bms_url


def _format_conditions_text(watch: Watch) -> str:
    parts: list[str] = []
    if watch.preferred_row:
        parts.append(f"Row {watch.preferred_row}")
    if watch.seat_range_start is not None or watch.seat_range_end is not None:
        start = watch.seat_range_start if watch.seat_range_start is not None else 1
        end = watch.seat_range_end if watch.seat_range_end is not None else "end"
        parts.append(f"Seats {start}-{end}")
    if watch.min_consecutive_seats and watch.min_consecutive_seats > 1:
        parts.append(f"Min {watch.min_consecutive_seats} consecutive")
    return " | ".join(parts) if parts else "Any available showtime/seat"


def watch_conditions_text(watch: Watch) -> str:
    return _format_conditions_text(watch)


def watch_to_dict(watch: Watch) -> dict[str, Any]:
    try:
        matched = json.loads(watch.last_matched_seats_json or "[]")
        if not isinstance(matched, list):
            matched = []
    except Exception:
        matched = []

    action_url = choose_action_url(
        seat_layout_url=watch.seat_layout_url,
        showtime_url=watch.showtime_url,
        theatre_url=watch.theatre_url,
        movie_url=watch.movie_url,
        primary_url=watch.primary_url,
    )

    return {
        "id": watch.id,
        "name": watch.name or watch.movie_name or f"Watch #{watch.id}",
        "campaign_id": watch.campaign_id,
        "theatre_id": watch.theatre_id,
        "primary_url": watch.primary_url,
        "url_type": watch.url_type,
        "movie_url": watch.movie_url,
        "theatre_url": watch.theatre_url,
        "showtime_url": watch.showtime_url,
        "seat_layout_url": watch.seat_layout_url,
        "movie_name": watch.movie_name,
        "theatre_name": watch.theatre_name,
        "screen_number": watch.screen_number,
        "city": watch.city,
        "event_code": watch.event_code,
        "venue_code": watch.venue_code,
        "session_id": watch.session_id,
        "show_date": watch.show_date,
        "showtime": watch.showtime,
        "preferred_row": watch.preferred_row,
        "seat_range_start": watch.seat_range_start,
        "seat_range_end": watch.seat_range_end,
        "min_consecutive_seats": watch.min_consecutive_seats,
        "interval_seconds": watch.interval_seconds,
        "is_active": watch.is_active,
        "is_paused": watch.is_paused,
        "is_simulated": watch.is_simulated,
        "status": watch.status,
        "last_known_status": watch.last_known_status,
        "reopen_cycle": watch.reopen_cycle,
        "matched_seats": matched,
        "last_source": watch.last_source,
        "last_attempted_check": watch.last_attempted_check,
        "last_successful_check": watch.last_successful_check,
        "last_error": watch.last_error,
        "last_error_code": watch.last_error_code,
        "consecutive_errors": watch.consecutive_errors,
        "action_url": action_url,
        "created_at": watch.created_at,
        "updated_at": watch.updated_at,
    }


def create_watch(session: Session, data: WatchCreate) -> Watch:
    """Create a watch, enriching missing fields from the parsed BookMyShow URL(s)."""
    parsed = parse_bms_url(data.primary_url)

    movie_url = data.movie_url or (data.primary_url if parsed.url_type == "movie" else "")
    theatre_url = data.theatre_url or (data.primary_url if parsed.url_type == "theatre" else "")
    showtime_url = data.showtime_url or (data.primary_url if parsed.url_type == "showtime" else "")
    seat_layout_url = data.seat_layout_url or (data.primary_url if parsed.url_type == "seat_layout" else "")

    # Also pull supplemental codes if user pasted multiple URLs
    extra_codes = {}
    for u in (movie_url, theatre_url, showtime_url, seat_layout_url):
        if u and u != data.primary_url:
            p = parse_bms_url(u)
            for attr in ("city", "movie_name", "theatre_name", "event_code", "venue_code", "session_id", "show_date"):
                if getattr(p, attr) and not extra_codes.get(attr):
                    extra_codes[attr] = getattr(p, attr)

    movie_name = data.movie_name or parsed.movie_name or extra_codes.get("movie_name", "")
    theatre_name = data.theatre_name or parsed.theatre_name or extra_codes.get("theatre_name", "")
    city = data.city or parsed.city or extra_codes.get("city", "")
    show_date = data.show_date or parsed.show_date or extra_codes.get("show_date", "")

    display_name = data.name.strip() or (
        f"{movie_name or 'BookMyShow Watch'}"
        + (f" @ {theatre_name}" if theatre_name else "")
    )

    watch = Watch(
        name=display_name[:200],
        primary_url=data.primary_url,
        url_type=parsed.url_type,
        movie_url=movie_url,
        theatre_url=theatre_url,
        showtime_url=showtime_url,
        seat_layout_url=seat_layout_url,
        movie_name=movie_name,
        theatre_name=theatre_name,
        screen_number=data.screen_number.strip(),
        city=city,
        event_code=parsed.event_code or extra_codes.get("event_code", ""),
        venue_code=parsed.venue_code or extra_codes.get("venue_code", ""),
        session_id=parsed.session_id or extra_codes.get("session_id", ""),
        show_date=show_date,
        showtime=data.showtime.strip(),
        preferred_row=data.preferred_row,
        seat_range_start=data.seat_range_start,
        seat_range_end=data.seat_range_end,
        min_consecutive_seats=data.min_consecutive_seats,
        interval_seconds=data.interval_seconds,
        is_active=True,
        is_paused=False,
        is_simulated=data.is_simulated,
        status="WAITING",
        last_known_status="WAITING",
    )
    session.add(watch)
    session.flush()
    return watch


def update_watch(session: Session, watch: Watch, data: WatchUpdate) -> Watch:
    """Update editable watch fields and re-parse URL metadata if URL changed."""
    payload = data.model_dump(exclude_unset=True)

    # Validate combined seat range after update
    new_start = payload.get("seat_range_start", watch.seat_range_start)
    new_end = payload.get("seat_range_end", watch.seat_range_end)
    if new_start is not None and new_end is not None and new_end < new_start:
        raise ValueError("seat_range_end must be greater than or equal to seat_range_start.")

    for field_name, val in payload.items():
        if val is None and field_name not in ("seat_range_start", "seat_range_end"):
            continue
        setattr(watch, field_name, val)

    if "primary_url" in payload and payload["primary_url"]:
        parsed = parse_bms_url(payload["primary_url"])
        watch.url_type = parsed.url_type
        if parsed.event_code:
            watch.event_code = parsed.event_code
        if parsed.venue_code:
            watch.venue_code = parsed.venue_code
        if parsed.session_id:
            watch.session_id = parsed.session_id
        if parsed.city and not watch.city:
            watch.city = parsed.city

    if "is_paused" in payload:
        if payload["is_paused"]:
            watch.status = "PAUSED"
        elif watch.status == "PAUSED":
            watch.status = watch.last_known_status or "WAITING"

    session.flush()
    return watch
