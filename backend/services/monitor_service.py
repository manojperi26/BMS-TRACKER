"""Core monitoring orchestration engine.

Implements all three independent availability detectors:
  A. Showtime Availability  -> fires immediately when a new/unlisted showtime opens
                               (never blocked by slow detailed seat checks).
  B. Seat Availability      -> checks exact row, seat range, and consecutive seats
                               ONLY from verified seat-layout data.
  C. Sold-Out Reopening     -> detects SOLD_OUT -> AVAILABLE transitions, increments
                               `reopen_cycle` so genuine reopenings notify cleanly
                               while unchanged states stay deduplicated.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import db_session
from backend.models.db_models import (
    AvailabilityHistory,
    CheckHistory,
    Screening,
    Watch,
)
from backend.monitors.fetcher import fetch_bms_page
from backend.monitors.parsers import ParsedPageData, ParsedShowtime, parse_bms_html_and_json
from backend.monitors.seat_matcher import match_seats
from backend.monitors.simulator import build_simulated_page_data
from backend.monitors.url_parser import choose_action_url
from backend.notifications.dispatcher import dispatch_alert
from backend.services.settings_service import get_effective_settings
from backend.services.watch_service import watch_conditions_text

logger = logging.getLogger(__name__)

# Per-watch locks prevent overlapping scheduled + manual checks for the same watch
_WATCH_LOCKS: dict[int, asyncio.Lock] = {}
_LOCKS_GUARD = asyncio.Lock()


async def _get_watch_lock(watch_id: int) -> asyncio.Lock:
    async with _LOCKS_GUARD:
        lock = _WATCH_LOCKS.get(watch_id)
        if lock is None:
            lock = asyncio.Lock()
            _WATCH_LOCKS[watch_id] = lock
        return lock


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _upsert_screening(session: Session, watch: Watch, st: ParsedShowtime, is_simulated: bool) -> tuple[Screening, str]:
    """Upsert a screening row and return (screening, previous_status)."""
    theatre = (st.theatre_name or watch.theatre_name or "").strip()
    screen = (st.screen_number or watch.screen_number or "").strip()
    show_date = (st.show_date or watch.show_date or "").strip()
    showtime = (st.showtime or watch.showtime or "").strip()

    existing = (
        session.query(Screening)
        .filter_by(
            watch_id=watch.id,
            theatre_name=theatre,
            screen_number=screen,
            show_date=show_date,
            showtime=showtime,
        )
        .first()
    )
    now = _utcnow()
    if existing:
        prev_status = existing.status
        if prev_status == "SOLD_OUT" and st.status == "AVAILABLE":
            existing.reopen_cycle += 1
        existing.status = st.status
        existing.available_seats_count = st.available_seats_count
        if st.seat_layout_url:
            existing.seat_layout_url = st.seat_layout_url
        existing.is_simulated = is_simulated
        existing.last_seen_at = now
        session.flush()
        return existing, prev_status

    created = Screening(
        watch_id=watch.id,
        movie_name=watch.movie_name or "",
        theatre_name=theatre,
        screen_number=screen,
        show_date=show_date,
        showtime=showtime,
        status=st.status,
        available_seats_count=st.available_seats_count,
        seat_layout_url=st.seat_layout_url or watch.seat_layout_url,
        reopen_cycle=0,
        is_simulated=is_simulated,
        last_seen_at=now,
    )
    session.add(created)
    session.flush()
    return created, "UNLISTED"


def _showtime_matches_filters(st: ParsedShowtime, watch: Watch) -> bool:
    """Return True if a discovered showtime satisfies optional screen/showtime/date filters."""
    if watch.screen_number and st.screen_number:
        if watch.screen_number.strip().lower() not in st.screen_number.strip().lower():
            return False
    if watch.showtime and st.showtime:
        if watch.showtime.strip().lower() != st.showtime.strip().lower():
            return False
    if watch.show_date and st.show_date:
        if watch.show_date.strip() != st.show_date.strip():
            return False
    return True


def _record_availability_event(
    session: Session,
    watch_id: int,
    screening_id: int | None,
    event_type: str,
    previous_status: str,
    new_status: str,
    matched_seats: list[str],
    details: str,
    is_simulated: bool,
) -> None:
    session.add(
        AvailabilityHistory(
            watch_id=watch_id,
            screening_id=screening_id,
            event_type=event_type,
            previous_status=previous_status,
            new_status=new_status,
            matched_seats_json=json.dumps(sorted(matched_seats)),
            details=details,
            is_simulated=is_simulated,
            detected_at=_utcnow(),
        )
    )
    session.flush()


async def process_parsed_data(
    session: Session,
    watch: Watch,
    parsed: ParsedPageData,
    fetch_method: str,
    http_status: int | None,
    duration_ms: int,
    is_simulated: bool = False,
) -> dict[str, Any]:
    """Run Detectors A, B, and C against parsed data, update DB, and dispatch alerts."""
    now = _utcnow()
    watch.last_attempted_check = now
    watch.last_successful_check = now
    watch.last_error = ""
    watch.last_error_code = ""
    watch.consecutive_errors = 0
    watch.last_source = parsed.parser_source
    watch.is_simulated = is_simulated or watch.is_simulated

    if parsed.movie_name and not watch.movie_name:
        watch.movie_name = parsed.movie_name
    if parsed.theatre_name and not watch.theatre_name:
        watch.theatre_name = parsed.theatre_name
    if parsed.screen_number and not watch.screen_number:
        watch.screen_number = parsed.screen_number

    prev_watch_status = watch.last_known_status or "WAITING"
    previous_matched_set = set()
    try:
        previous_matched_set = set(json.loads(watch.last_matched_seats_json or "[]"))
    except Exception:
        pass

    notifications_sent: list[dict[str, Any]] = []
    events_triggered: list[str] = []
    conditions_text = watch_conditions_text(watch)
    base_action_url = choose_action_url(
        seat_layout_url=watch.seat_layout_url,
        showtime_url=watch.showtime_url,
        theatre_url=watch.theatre_url,
        movie_url=watch.movie_url,
        primary_url=watch.primary_url,
    )

    # ------------------------------------------------------------------
    # DETECTOR A & C (Part 1): Showtimes & Sold-Out Reopening
    # Alert IMMEDIATELY before running any detailed seat matching!
    # ------------------------------------------------------------------
    any_showtime_open = False
    primary_screening_id: int | None = None
    best_seat_layout_url = watch.seat_layout_url

    for st in parsed.showtimes:
        if not _showtime_matches_filters(st, watch):
            continue
        if st.seat_layout_url and not best_seat_layout_url:
            best_seat_layout_url = st.seat_layout_url

        screening, prev_sc_status = _upsert_screening(session, watch, st, is_simulated=is_simulated)
        if primary_screening_id is None:
            primary_screening_id = screening.id

        action_url = choose_action_url(
            seat_layout_url=st.seat_layout_url,
            showtime_url=watch.showtime_url,
            theatre_url=watch.theatre_url,
            movie_url=watch.movie_url,
            primary_url=watch.primary_url,
        )

        if st.status == "AVAILABLE":
            any_showtime_open = True
            if prev_sc_status == "SOLD_OUT":
                # Detector C: Sold-out reopening!
                events_triggered.append("REOPENED")
                _record_availability_event(
                    session,
                    watch.id,
                    screening.id,
                    "REOPENED",
                    "SOLD_OUT",
                    "AVAILABLE",
                    [],
                    f"Screening reopened: {st.theatre_name or watch.theatre_name} {st.showtime}",
                    is_simulated=is_simulated,
                )
                sent = await dispatch_alert(
                    session=session,
                    watch_id=watch.id,
                    movie_name=watch.movie_name,
                    theatre_name=st.theatre_name or watch.theatre_name,
                    screen_number=st.screen_number or watch.screen_number,
                    show_date=st.show_date or watch.show_date,
                    showtime=st.showtime or watch.showtime,
                    availability_type="SOLD_OUT_REOPENED",
                    verified_seats=[],
                    conditions_text=conditions_text,
                    action_url=action_url,
                    reopen_cycle=screening.reopen_cycle,
                    is_simulated=is_simulated,
                )
                notifications_sent.extend(sent)
            elif prev_sc_status in ("UNLISTED", "WAITING"):
                # Detector A: New / newly listed showtime!
                events_triggered.append("NEW_SHOWTIME")
                _record_availability_event(
                    session,
                    watch.id,
                    screening.id,
                    "NEW_SHOWTIME",
                    prev_sc_status,
                    "AVAILABLE",
                    [],
                    f"New showtime available: {st.theatre_name or watch.theatre_name} {st.showtime}",
                    is_simulated=is_simulated,
                )
                sent = await dispatch_alert(
                    session=session,
                    watch_id=watch.id,
                    movie_name=watch.movie_name,
                    theatre_name=st.theatre_name or watch.theatre_name,
                    screen_number=st.screen_number or watch.screen_number,
                    show_date=st.show_date or watch.show_date,
                    showtime=st.showtime or watch.showtime,
                    availability_type="NEW_SHOWTIME",
                    verified_seats=[],
                    conditions_text=conditions_text,
                    action_url=action_url,
                    reopen_cycle=screening.reopen_cycle,
                    is_simulated=is_simulated,
                )
                notifications_sent.extend(sent)
        elif st.status == "SOLD_OUT" and prev_sc_status == "AVAILABLE":
            _record_availability_event(
                session,
                watch.id,
                screening.id,
                "SOLD_OUT",
                "AVAILABLE",
                "SOLD_OUT",
                [],
                f"Screening became sold out: {st.theatre_name or watch.theatre_name} {st.showtime}",
                is_simulated=is_simulated,
            )

    # ------------------------------------------------------------------
    # DETECTOR B: Verified Seat Layout & Consecutive Seat Matching
    # ------------------------------------------------------------------
    seat_summary = ""
    matched_seats: list[str] = []
    seat_match_found = False

    if parsed.has_verified_seat_layout:
        seat_result = match_seats(
            seats=parsed.seats,
            preferred_row=watch.preferred_row,
            seat_range_start=watch.seat_range_start,
            seat_range_end=watch.seat_range_end,
            min_consecutive_seats=watch.min_consecutive_seats,
        )
        seat_summary = seat_result.summary
        matched_seats = seat_result.matched_seats
        seat_match_found = seat_result.has_match

        if seat_match_found:
            new_match_set = set(matched_seats)
            if new_match_set != previous_matched_set or prev_watch_status == "SOLD_OUT":
                if prev_watch_status == "SOLD_OUT":
                    watch.reopen_cycle += 1
                events_triggered.append("SEAT_MATCH")
                _record_availability_event(
                    session,
                    watch.id,
                    primary_screening_id,
                    "SEAT_MATCH",
                    prev_watch_status,
                    "AVAILABLE",
                    matched_seats,
                    seat_result.summary,
                    is_simulated=is_simulated,
                )
                sent = await dispatch_alert(
                    session=session,
                    watch_id=watch.id,
                    movie_name=watch.movie_name,
                    theatre_name=watch.theatre_name,
                    screen_number=watch.screen_number,
                    show_date=watch.show_date,
                    showtime=watch.showtime,
                    availability_type="SEAT_AVAILABLE",
                    verified_seats=matched_seats,
                    conditions_text=conditions_text,
                    action_url=best_seat_layout_url or base_action_url,
                    reopen_cycle=watch.reopen_cycle,
                    is_simulated=is_simulated,
                )
                notifications_sent.extend(sent)

    # ------------------------------------------------------------------
    # Determine overall watch status & Detector C (watch-level fallback)
    # ------------------------------------------------------------------
    if seat_match_found or any_showtime_open:
        new_status = "AVAILABLE"
    elif parsed.is_sold_out:
        new_status = "SOLD_OUT"
    elif parsed.is_waiting:
        new_status = "WAITING"
    else:
        # Seat layout fetched, seats open overall, but none match user's row/range/consecutive filter
        new_status = "WAITING"

    # Handle case where page-level state reopened without explicit showtime rows
    if prev_watch_status == "SOLD_OUT" and new_status == "AVAILABLE" and "REOPENED" not in events_triggered:
        watch.reopen_cycle += 1
        if "SEAT_MATCH" not in events_triggered:
            events_triggered.append("REOPENED")
            _record_availability_event(
                session,
                watch.id,
                primary_screening_id,
                "REOPENED",
                "SOLD_OUT",
                "AVAILABLE",
                matched_seats,
                "Previously sold-out screening reopened.",
                is_simulated=is_simulated,
            )
            sent = await dispatch_alert(
                session=session,
                watch_id=watch.id,
                movie_name=watch.movie_name,
                theatre_name=watch.theatre_name,
                screen_number=watch.screen_number,
                show_date=watch.show_date,
                showtime=watch.showtime,
                availability_type="SOLD_OUT_REOPENED",
                verified_seats=matched_seats,
                conditions_text=conditions_text,
                action_url=best_seat_layout_url or base_action_url,
                reopen_cycle=watch.reopen_cycle,
                is_simulated=is_simulated,
            )
            notifications_sent.extend(sent)

    if new_status == "SOLD_OUT" and prev_watch_status != "SOLD_OUT" and not parsed.showtimes:
        _record_availability_event(
            session,
            watch.id,
            primary_screening_id,
            "SOLD_OUT",
            prev_watch_status,
            "SOLD_OUT",
            [],
            seat_summary or "Screening marked sold out.",
            is_simulated=is_simulated,
        )

    watch.last_known_status = new_status
    watch.status = "PAUSED" if watch.is_paused else new_status
    watch.last_matched_seats_json = json.dumps(sorted(matched_seats))

    summary_parts = [f"Status: {new_status}"]
    if parsed.showtimes:
        open_cnt = sum(1 for s in parsed.showtimes if s.status == "AVAILABLE")
        summary_parts.append(f"{open_cnt}/{len(parsed.showtimes)} showtime(s) open")
    if seat_summary:
        summary_parts.append(seat_summary)
    elif parsed.notes:
        summary_parts.append(parsed.notes)
    summary_text = " | ".join(summary_parts)

    session.add(
        CheckHistory(
            watch_id=watch.id,
            success=True,
            resulting_status=new_status,
            fetch_method=fetch_method,
            http_status=http_status,
            duration_ms=duration_ms,
            summary=summary_text,
            is_simulated=is_simulated,
            checked_at=now,
        )
    )
    session.flush()

    return {
        "ok": True,
        "watch_id": watch.id,
        "status": new_status,
        "events_triggered": events_triggered,
        "matched_seats": matched_seats,
        "summary": summary_text,
        "notifications": notifications_sent,
        "is_simulated": is_simulated,
    }


def record_check_failure(
    session: Session,
    watch: Watch,
    fetch_method: str,
    error_code: str,
    error_message: str,
    http_status: int | None = None,
    duration_ms: int = 0,
    is_simulated: bool = False,
) -> dict[str, Any]:
    """Persist a failed check explicitly without reporting false availability."""
    now = _utcnow()
    watch.last_attempted_check = now
    watch.last_error = error_message[:1000]
    watch.last_error_code = error_code[:64]
    watch.consecutive_errors += 1
    if not watch.is_paused:
        watch.status = "ERROR"

    session.add(
        CheckHistory(
            watch_id=watch.id,
            success=False,
            resulting_status="ERROR",
            fetch_method=fetch_method,
            http_status=http_status,
            duration_ms=duration_ms,
            summary=f"Check failed [{error_code}]",
            error_code=error_code[:64],
            error_message=error_message[:1000],
            is_simulated=is_simulated,
            checked_at=now,
        )
    )
    session.flush()
    return {
        "ok": False,
        "watch_id": watch.id,
        "status": "ERROR",
        "error_code": error_code,
        "error_message": error_message,
        "is_simulated": is_simulated,
    }


async def run_watch_check(watch_id: int, manual: bool = False) -> dict[str, Any]:
    """Execute one non-overlapping live check for a watch."""
    lock = await _get_watch_lock(watch_id)
    if lock.locked():
        logger.info("Skipping overlapping check for watch #%s (already running)", watch_id)
        return {"ok": False, "watch_id": watch_id, "skipped": True, "reason": "CHECK_ALREADY_RUNNING"}

    async with lock:
        env = get_settings()
        with db_session() as session:
            watch = session.get(Watch, watch_id)
            if not watch:
                return {"ok": False, "watch_id": watch_id, "error_code": "NOT_FOUND", "error_message": "Watch not found."}
            if watch.is_paused and not manual:
                return {"ok": False, "watch_id": watch_id, "skipped": True, "reason": "WATCH_PAUSED"}

            target_url = choose_action_url(
                seat_layout_url=watch.seat_layout_url,
                showtime_url=watch.showtime_url,
                theatre_url=watch.theatre_url,
                movie_url=watch.movie_url,
                primary_url=watch.primary_url,
            )
            url_type = watch.url_type
            cfg = get_effective_settings(session)
            fetch_mode = str(cfg.get("fetch_mode") or env.fetch_mode)

        # Perform network fetch outside DB transaction so SQLite is never locked during I/O
        fetch_res = await fetch_bms_page(
            url=target_url,
            fetch_mode=fetch_mode,
            url_type=url_type,
            playwright_enabled=env.playwright_enabled,
            playwright_headless=env.playwright_headless,
            timeout_seconds=env.request_timeout_seconds,
        )

        with db_session() as session:
            watch = session.get(Watch, watch_id)
            if not watch:
                return {"ok": False, "watch_id": watch_id, "error_code": "NOT_FOUND"}

            if not fetch_res.ok:
                logger.warning("Watch #%s failed [%s]: %s", watch_id, fetch_res.error_code, fetch_res.error_message)
                return record_check_failure(
                    session=session,
                    watch=watch,
                    fetch_method=fetch_res.method,
                    error_code=fetch_res.error_code,
                    error_message=fetch_res.error_message,
                    http_status=fetch_res.http_status,
                    duration_ms=fetch_res.duration_ms,
                    is_simulated=False,
                )

            parsed = parse_bms_html_and_json(
                html=fetch_res.html,
                captured_json_payloads=fetch_res.captured_json,
                url_type=url_type,
            )
            result = await process_parsed_data(
                session=session,
                watch=watch,
                parsed=parsed,
                fetch_method=fetch_res.method,
                http_status=fetch_res.http_status,
                duration_ms=fetch_res.duration_ms,
                is_simulated=False,
            )
            logger.info("Watch #%s checked via %s -> %s", watch_id, fetch_res.method, result["status"])
            return result


async def run_simulated_check(
    watch_id: int,
    scenario: str,
    available_seats: list[str] | None = None,
    showtimes_override: list[dict[str, Any]] | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Run a clearly-tagged simulated check for testing and E2E verification."""
    lock = await _get_watch_lock(watch_id)
    async with lock:
        started = time.monotonic()
        with db_session() as session:
            watch = session.get(Watch, watch_id)
            if not watch:
                return {"ok": False, "watch_id": watch_id, "error_code": "NOT_FOUND", "error_message": "Watch not found."}

            if scenario == "waf_error":
                msg = note or "[SIMULATED] HTTP 403 Forbidden from Cloudflare WAF — automated access blocked."
                return record_check_failure(
                    session=session,
                    watch=watch,
                    fetch_method="simulator",
                    error_code="WAF_BLOCKED",
                    error_message=msg,
                    http_status=403,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    is_simulated=True,
                )

            parsed = build_simulated_page_data(
                scenario=scenario,
                movie_name=watch.movie_name,
                theatre_name=watch.theatre_name,
                screen_number=watch.screen_number,
                show_date=watch.show_date,
                showtime=watch.showtime,
                seat_layout_url=watch.seat_layout_url,
                preferred_row=watch.preferred_row or "K",
                available_seats=available_seats,
                showtimes_override=showtimes_override,
            )
            if note:
                parsed.notes = f"[SIMULATED] {note}"

            return await process_parsed_data(
                session=session,
                watch=watch,
                parsed=parsed,
                fetch_method="simulator",
                http_status=200,
                duration_ms=max(1, int((time.monotonic() - started) * 1000)),
                is_simulated=True,
            )
