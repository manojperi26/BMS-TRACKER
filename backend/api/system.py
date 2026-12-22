"""Health check, dashboard overview statistics, notifications list, and logs."""

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.database import get_db
from backend.logging_config import get_recent_logs
from backend.models.db_models import CheckHistory, NotificationHistory, Screening, Watch
from backend.scheduler import get_scheduler
from backend.security import require_auth

router = APIRouter(prefix="/api", tags=["system"])

_START_TIME = time.monotonic()


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Unauthenticated minimal health-check endpoint for Docker & uptime probes."""
    db_ok = True
    try:
        db.query(func.count(Watch.id)).scalar()
    except Exception:
        db_ok = False
    sched = get_scheduler()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "scheduler_running": sched.is_running,
        "scheduled_jobs": sched.job_count(),
        "uptime_seconds": int(time.monotonic() - _START_TIME),
    }


@router.get("/overview", dependencies=[Depends(require_auth)])
def dashboard_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    watches = db.query(Watch).all()
    total_active = sum(1 for w in watches if w.is_active and not w.is_paused)
    available_screenings = db.query(func.count(Screening.id)).filter(Screening.status == "AVAILABLE").scalar() or 0
    sold_out_screenings = db.query(func.count(Screening.id)).filter(Screening.status == "SOLD_OUT").scalar() or 0
    failed_tasks = sum(1 for w in watches if w.status == "ERROR" and not w.is_paused)
    paused_tasks = sum(1 for w in watches if w.is_paused)

    seat_matches = 0
    for w in watches:
        if w.status == "AVAILABLE":
            try:
                seats = json.loads(w.last_matched_seats_json or "[]")
                if seats:
                    seat_matches += 1
            except Exception:
                pass

    last_check = db.query(CheckHistory).order_by(desc(CheckHistory.checked_at)).first()
    total_notifications = db.query(func.count(NotificationHistory.id)).filter(
        NotificationHistory.status == "SENT"
    ).scalar() or 0

    sched = get_scheduler()
    env = get_settings()
    return {
        "total_watches": len(watches),
        "total_active_watches": total_active,
        "available_screenings": available_screenings,
        "available_seat_matches": seat_matches,
        "sold_out_screenings": sold_out_screenings,
        "failed_monitoring_tasks": failed_tasks,
        "paused_watches": paused_tasks,
        "total_notifications_sent": total_notifications,
        "last_monitoring_activity": last_check.checked_at if last_check else None,
        "last_activity_summary": last_check.summary if last_check else "",
        "scheduler_running": sched.is_running,
        "scheduled_jobs": sched.job_count(),
        "timezone": env.timezone,
        "simulator_enabled": env.enable_simulator,
    }


@router.get("/notifications", dependencies=[Depends(require_auth)])
def list_notifications(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        db.query(NotificationHistory)
        .order_by(desc(NotificationHistory.sent_at))
        .limit(limit)
        .all()
    )
    return [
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
        for n in rows
    ]


@router.get("/logs", dependencies=[Depends(require_auth)])
def list_logs(
    limit: int = Query(default=150, ge=1, le=400),
    level: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    return get_recent_logs(limit=limit, level=level)
