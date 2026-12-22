"""Watchlist CRUD, URL inspection, manual checks, and simulator endpoints."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import get_db
from backend.models.db_models import (
    AvailabilityHistory,
    CheckHistory,
    NotificationHistory,
    Screening,
    Watch,
)
from backend.models.schemas import (
    SimulationRequest,
    UrlInspectRequest,
    WatchCreate,
    WatchUpdate,
)
from backend.monitors.url_parser import parse_bms_url
from backend.scheduler import get_scheduler
from backend.security import require_auth
from backend.services.monitor_service import run_simulated_check, run_watch_check
from backend.services.watch_service import create_watch, update_watch, watch_to_dict

router = APIRouter(prefix="/api/watches", tags=["watches"], dependencies=[Depends(require_auth)])


@router.post("/inspect-url")
def inspect_url(payload: UrlInspectRequest) -> dict[str, Any]:
    """Validate a BookMyShow URL and return extracted movie/theatre/date metadata."""
    try:
        parsed = parse_bms_url(payload.url)
        return {"ok": True, "parsed": parsed.to_dict()}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("")
def list_watches(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    watches = db.query(Watch).order_by(desc(Watch.updated_at), desc(Watch.id)).all()
    return [watch_to_dict(w) for w in watches]


@router.post("", status_code=status.HTTP_201_CREATED)
def add_watch(payload: WatchCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        watch = create_watch(db, payload)
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    get_scheduler().schedule_watch(
        watch_id=watch.id,
        interval_seconds=watch.interval_seconds,
        is_paused=watch.is_paused,
    )
    return watch_to_dict(watch)


def _get_watch_or_404(db: Session, watch_id: int) -> Watch:
    watch = db.get(Watch, watch_id)
    if not watch:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Watch not found.")
    return watch


@router.get("/{watch_id}")
def get_watch_detail(watch_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    watch = _get_watch_or_404(db, watch_id)

    screenings = (
        db.query(Screening)
        .filter_by(watch_id=watch_id)
        .order_by(desc(Screening.last_seen_at))
        .limit(50)
        .all()
    )
    avail_history = (
        db.query(AvailabilityHistory)
        .filter_by(watch_id=watch_id)
        .order_by(desc(AvailabilityHistory.detected_at))
        .limit(50)
        .all()
    )
    notif_history = (
        db.query(NotificationHistory)
        .filter_by(watch_id=watch_id)
        .order_by(desc(NotificationHistory.sent_at))
        .limit(50)
        .all()
    )
    check_history = (
        db.query(CheckHistory)
        .filter_by(watch_id=watch_id)
        .order_by(desc(CheckHistory.checked_at))
        .limit(50)
        .all()
    )

    return {
        "watch": watch_to_dict(watch),
        "screenings": [
            {
                "id": s.id,
                "watch_id": s.watch_id,
                "movie_name": s.movie_name,
                "theatre_name": s.theatre_name,
                "screen_number": s.screen_number,
                "show_date": s.show_date,
                "showtime": s.showtime,
                "status": s.status,
                "available_seats_count": s.available_seats_count,
                "seat_layout_url": s.seat_layout_url,
                "reopen_cycle": s.reopen_cycle,
                "is_simulated": s.is_simulated,
                "last_seen_at": s.last_seen_at,
            }
            for s in screenings
        ],
        "availability_history": [
            {
                "id": a.id,
                "watch_id": a.watch_id,
                "event_type": a.event_type,
                "previous_status": a.previous_status,
                "new_status": a.new_status,
                "matched_seats": json.loads(a.matched_seats_json or "[]"),
                "details": a.details,
                "is_simulated": a.is_simulated,
                "detected_at": a.detected_at,
            }
            for a in avail_history
        ],
        "notification_history": [
            {
                "id": n.id,
                "watch_id": n.watch_id,
                "event_key": n.event_key,
                "channel": n.channel,
                "availability_type": n.availability_type,
                "title": n.title,
                "message": n.message,
                "verified_seats": json.loads(n.verified_seats_json or "[]"),
                "action_url": n.action_url,
                "status": n.status,
                "error_detail": n.error_detail,
                "is_simulated": n.is_simulated,
                "is_test": n.is_test,
                "sent_at": n.sent_at,
            }
            for n in notif_history
        ],
        "check_history": [
            {
                "id": c.id,
                "watch_id": c.watch_id,
                "success": c.success,
                "resulting_status": c.resulting_status,
                "fetch_method": c.fetch_method,
                "http_status": c.http_status,
                "duration_ms": c.duration_ms,
                "summary": c.summary,
                "error_code": c.error_code,
                "error_message": c.error_message,
                "is_simulated": c.is_simulated,
                "checked_at": c.checked_at,
            }
            for c in check_history
        ],
    }


@router.put("/{watch_id}")
def edit_watch(watch_id: int, payload: WatchUpdate, db: Session = Depends(get_db)) -> dict[str, Any]:
    watch = _get_watch_or_404(db, watch_id)
    try:
        update_watch(db, watch, payload)
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    get_scheduler().schedule_watch(
        watch_id=watch.id,
        interval_seconds=watch.interval_seconds,
        is_paused=watch.is_paused,
    )
    return watch_to_dict(watch)


@router.post("/{watch_id}/pause")
def pause_watch(watch_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    watch = _get_watch_or_404(db, watch_id)
    watch.is_paused = True
    watch.status = "PAUSED"
    db.commit()
    get_scheduler().remove_watch(watch.id)
    return watch_to_dict(watch)


@router.post("/{watch_id}/resume")
def resume_watch(watch_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    watch = _get_watch_or_404(db, watch_id)
    watch.is_paused = False
    watch.status = watch.last_known_status or "WAITING"
    db.commit()
    get_scheduler().schedule_watch(watch.id, watch.interval_seconds, is_paused=False)
    return watch_to_dict(watch)


@router.delete("/{watch_id}")
def delete_watch(watch_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    watch = _get_watch_or_404(db, watch_id)
    get_scheduler().remove_watch(watch.id)
    db.delete(watch)
    db.commit()
    return {"ok": True, "deleted_id": watch_id}


@router.post("/{watch_id}/check")
async def manual_check(watch_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    _get_watch_or_404(db, watch_id)
    return await run_watch_check(watch_id, manual=True)


@router.post("/{watch_id}/simulate")
async def simulate_watch_event(
    watch_id: int,
    payload: SimulationRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not get_settings().enable_simulator:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Simulator endpoints are disabled (ENABLE_SIMULATOR=false).",
        )
    _get_watch_or_404(db, watch_id)
    return await run_simulated_check(
        watch_id=watch_id,
        scenario=payload.scenario,
        available_seats=payload.available_seats,
        showtimes_override=payload.showtimes,
        note=payload.note,
    )
