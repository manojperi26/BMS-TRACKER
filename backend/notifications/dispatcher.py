"""Unified notification dispatcher with SQLite deduplication and history logging."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from backend.models.db_models import NotificationHistory
from backend.notifications.email_notifier import send_email_notification
from backend.notifications.ntfy import NotificationResult, send_ntfy_notification
from backend.services.dedup import compute_event_key, is_duplicate_notification
from backend.services.settings_service import get_effective_settings

logger = logging.getLogger(__name__)


def _format_now_ist(tz_name: str = "Asia/Kolkata") -> str:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    return datetime.now(timezone.utc).astimezone(tz).strftime("%d %b %Y, %I:%M:%S %p IST")


async def dispatch_alert(
    session: Session,
    watch_id: int | None,
    movie_name: str,
    theatre_name: str,
    screen_number: str,
    show_date: str,
    showtime: str,
    availability_type: str,
    verified_seats: list[str],
    conditions_text: str,
    action_url: str,
    reopen_cycle: int = 0,
    extra_tag: str = "",
    is_simulated: bool = False,
    is_test: bool = False,
    channels: tuple[str, ...] = ("ntfy", "email"),
    force_send: bool = False,
) -> list[dict]:
    """Dispatch availability alert across configured channels with deduplication."""
    cfg = get_effective_settings(session)
    detected_ist = _format_now_ist(str(cfg.get("timezone") or "Asia/Kolkata"))

    prefix = "[TEST] " if is_test else ("[SIMULATED] " if is_simulated else "")
    title = f"{prefix}{movie_name or 'BookMyShow'} — {availability_type}"
    seats_line = ", ".join(verified_seats) if verified_seats else "Verified listing open"

    body_lines = [
        f"Movie: {movie_name or 'N/A'}",
        f"Theatre: {theatre_name or 'N/A'}" + (f" (Screen {screen_number})" if screen_number else ""),
        f"Date: {show_date or 'N/A'} | Showtime (IST): {showtime or 'N/A'}",
        f"Type: {availability_type}",
        f"Seats: {seats_line}",
        f"Detected: {detected_ist}",
    ]
    if is_simulated:
        body_lines.append("[SIMULATED TEST EVENT — not live BookMyShow data]")
    message_text = "\n".join(body_lines)

    event_key = compute_event_key(
        watch_id=watch_id or 0,
        movie_name=movie_name,
        theatre_name=theatre_name,
        screen_number=screen_number,
        show_date=show_date,
        showtime=showtime,
        availability_type=availability_type,
        verified_seats=verified_seats,
        reopen_cycle=reopen_cycle,
        extra_tag=extra_tag or (f"test:{detected_ist}" if is_test else ""),
    )

    outcomes: list[dict] = []

    for channel in channels:
        if not force_send and is_duplicate_notification(session, event_key, channel):
            logger.info("Skipping duplicate %s notification (event_key=%s...)", channel, event_key[:12])
            outcomes.append({"channel": channel, "status": "DUPLICATE_SKIPPED", "event_key": event_key})
            continue

        result: NotificationResult
        if channel == "ntfy":
            if not cfg.get("ntfy_enabled") and not is_test:
                result = NotificationResult(
                    ok=False, channel="ntfy", status="SKIPPED", error_detail="ntfy disabled in settings."
                )
            else:
                result = await send_ntfy_notification(
                    server_url=str(cfg.get("ntfy_server_url") or "https://ntfy.sh"),
                    topic=str(cfg.get("ntfy_topic") or ""),
                    title=title,
                    message=message_text,
                    priority=int(cfg.get("ntfy_priority") or 5),
                    action_url=action_url,
                    tags=["ticket", "rotating_light"] if not is_test else ["white_check_mark"],
                    token=str(cfg.get("ntfy_token") or ""),
                )
        elif channel == "email":
            if not cfg.get("email_enabled") and not is_test:
                result = NotificationResult(
                    ok=False, channel="email", status="SKIPPED", error_detail="Email disabled in settings."
                )
            else:
                result = await send_email_notification(
                    smtp_host=str(cfg.get("smtp_host") or ""),
                    smtp_port=int(cfg.get("smtp_port") or 587),
                    smtp_username=str(cfg.get("smtp_username") or ""),
                    smtp_password=str(cfg.get("smtp_password") or ""),
                    from_email=str(cfg.get("smtp_from_email") or ""),
                    to_email=str(cfg.get("email_to") or ""),
                    subject=title,
                    movie_name=movie_name,
                    theatre_name=theatre_name,
                    screen_number=screen_number,
                    show_date=show_date,
                    showtime_ist=showtime,
                    availability_type=availability_type,
                    verified_seats=verified_seats,
                    conditions_text=conditions_text,
                    action_url=action_url,
                    detected_at_ist=detected_ist,
                    use_tls=bool(cfg.get("smtp_use_tls", True)),
                    use_ssl=bool(cfg.get("smtp_use_ssl", False)),
                    is_simulated=is_simulated,
                    is_test=is_test,
                )
        else:
            continue

        # Persist attempt unless it would collide on unique (event_key, channel)
        existing = (
            session.query(NotificationHistory)
            .filter_by(event_key=event_key, channel=channel)
            .first()
        )
        if existing:
            existing.status = result.status
            existing.error_detail = result.error_detail
            existing.message = message_text
            existing.sent_at = datetime.now(timezone.utc)
        else:
            session.add(
                NotificationHistory(
                    watch_id=watch_id,
                    event_key=event_key,
                    channel=channel,
                    availability_type=availability_type,
                    title=title,
                    message=message_text,
                    verified_seats_json=json.dumps(sorted(verified_seats)),
                    action_url=action_url,
                    status=result.status,
                    error_detail=result.error_detail,
                    is_simulated=is_simulated,
                    is_test=is_test,
                    sent_at=datetime.now(timezone.utc),
                )
            )
        session.flush()
        outcomes.append(
            {
                "channel": channel,
                "status": result.status,
                "event_key": event_key,
                "error_detail": result.error_detail,
            }
        )

    return outcomes
