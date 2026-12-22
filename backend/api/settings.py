"""Settings endpoints and notification channel test triggers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models.schemas import SettingsUpdateRequest
from backend.notifications.dispatcher import dispatch_alert
from backend.security import require_auth
from backend.services.settings_service import get_public_settings, update_settings

router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_auth)])


@router.get("")
def read_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    return get_public_settings(db)


@router.put("")
def save_settings(payload: SettingsUpdateRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        updated = update_settings(db, payload.model_dump(exclude_unset=True))
        db.commit()
        return updated
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/test-ntfy")
async def test_ntfy(db: Session = Depends(get_db)) -> dict[str, Any]:
    outcomes = await dispatch_alert(
        session=db,
        watch_id=None,
        movie_name="Test Movie Alert",
        theatre_name="AAA Cinemas",
        screen_number="7",
        show_date="2026-12-25",
        showtime="07:30 PM",
        availability_type="TEST_NOTIFICATION",
        verified_seats=["K17", "K18"],
        conditions_text="Row K | Seats 10-25 | Min 2 consecutive",
        action_url="https://in.bookmyshow.com/",
        is_simulated=True,
        is_test=True,
        channels=("ntfy",),
        force_send=True,
    )
    db.commit()
    res = outcomes[0] if outcomes else {"channel": "ntfy", "status": "FAILED", "error_detail": "No result"}
    return {"ok": res["status"] == "SENT", "result": res}


@router.post("/test-email")
async def test_email(db: Session = Depends(get_db)) -> dict[str, Any]:
    outcomes = await dispatch_alert(
        session=db,
        watch_id=None,
        movie_name="Test Movie Alert",
        theatre_name="AAA Cinemas",
        screen_number="7",
        show_date="2026-12-25",
        showtime="07:30 PM",
        availability_type="TEST_NOTIFICATION",
        verified_seats=["K17", "K18"],
        conditions_text="Row K | Seats 10-25 | Min 2 consecutive",
        action_url="https://in.bookmyshow.com/",
        is_simulated=True,
        is_test=True,
        channels=("email",),
        force_send=True,
    )
    db.commit()
    res = outcomes[0] if outcomes else {"channel": "email", "status": "FAILED", "error_detail": "No result"}
    return {"ok": res["status"] == "SENT", "result": res}
