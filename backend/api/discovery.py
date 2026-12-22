"""API routes for automatic city-wide theatre discovery & multi-theatre campaigns."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models.db_models import CityCampaign, DiscoveredTheatre, Watch
from backend.models.schemas import (
    CampaignDiscoverNewRequest,
    CityCampaignCreate,
    DiscoverTheatresRequest,
    ManualTheatreRequest,
)
from backend.monitors.cities import search_cities
from backend.scheduler import get_scheduler
from backend.security import require_auth
from backend.services.discovery_service import (
    add_manual_theatre,
    campaign_to_dict,
    create_campaign,
    list_campaigns,
    run_city_discovery,
    theatre_to_dict,
)
from backend.services.monitor_service import run_watch_check

router = APIRouter(prefix="/api/discovery", tags=["discovery"], dependencies=[Depends(require_auth)])


@router.get("/cities")
def list_cities(q: str = Query(default="", max_length=100)) -> list[dict[str, str]]:
    """Searchable directory of BookMyShow cities."""
    return search_cities(q)


@router.get("/theatres")
def list_discovered_theatres(
    city_slug: str = Query(..., min_length=2, max_length=100),
    q: str = Query(default="", max_length=120),
    supported_only: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List persisted discovered theatres for a city with optional name/location filter."""
    query = db.query(DiscoveredTheatre).filter(
        DiscoveredTheatre.city_slug == city_slug.strip().lower(),
        DiscoveredTheatre.is_active.is_(True),
    )
    if supported_only:
        query = query.filter(DiscoveredTheatre.is_supported.is_(True))
    term = q.strip()
    if term:
        like = f"%{term}%"
        query = query.filter(
            or_(
                DiscoveredTheatre.theatre_name.ilike(like),
                DiscoveredTheatre.location.ilike(like),
                DiscoveredTheatre.venue_code.ilike(like),
            )
        )
    rows = query.order_by(DiscoveredTheatre.is_supported.desc(), DiscoveredTheatre.theatre_name).all()
    return [theatre_to_dict(t) for t in rows]


@router.post("/theatres/discover")
async def discover_theatres(
    payload: DiscoverTheatresRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Fetch real BookMyShow theatres for the selected city and persist without duplicates."""
    try:
        res = await run_city_discovery(
            session=db,
            city_slug=payload.city_slug,
            simulate=payload.simulate,
            simulate_include_extra=payload.simulate_include_extra,
        )
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # Schedule any watches auto-created for active campaigns with auto_add_new_theatres=True
    sched = get_scheduler()
    for w in res.get("new_watches_created", []):
        sched.schedule_watch(w["id"], w["interval_seconds"], is_paused=w["is_paused"])
    return res


@router.post("/theatres/manual", status_code=status.HTTP_201_CREATED)
def manual_add_theatre(
    payload: ManualTheatreRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Add a real BookMyShow theatre URL manually (helpful when cloud IPs hit WAF blocks)."""
    try:
        theatre = add_manual_theatre(db, payload)
        db.commit()
        return theatre_to_dict(theatre)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/campaigns")
def get_campaigns(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return list_campaigns(db)


@router.post("/campaigns", status_code=status.HTTP_201_CREATED)
def start_campaign(
    payload: CityCampaignCreate,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a multi-theatre monitoring campaign and schedule each theatre independently."""
    try:
        campaign, created_watches, skipped = create_campaign(db, payload)
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    sched = get_scheduler()
    for w in created_watches:
        sched.schedule_watch(w.id, w.interval_seconds, is_paused=w.is_paused)

    out = campaign_to_dict(db, campaign, include_watches=True)
    out["skipped_unsupported"] = skipped
    return out


def _get_campaign_or_404(db: Session, campaign_id: int) -> CityCampaign:
    camp = db.get(CityCampaign, campaign_id)
    if not camp:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found.")
    return camp


@router.get("/campaigns/{campaign_id}")
def get_campaign_detail(campaign_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    camp = _get_campaign_or_404(db, campaign_id)
    return campaign_to_dict(db, camp, include_watches=True)


@router.post("/campaigns/{campaign_id}/discover-new")
async def discover_new_for_campaign(
    campaign_id: int,
    payload: CampaignDiscoverNewRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    camp = _get_campaign_or_404(db, campaign_id)
    req = payload or CampaignDiscoverNewRequest()
    try:
        res = await run_city_discovery(
            session=db,
            city_slug=camp.city_slug,
            simulate=req.simulate,
            simulate_include_extra=req.simulate_include_extra,
            enroll_campaign_id=camp.id,
        )
        db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    sched = get_scheduler()
    for w in res.get("new_watches_created", []):
        sched.schedule_watch(w["id"], w["interval_seconds"], is_paused=w["is_paused"])

    res["campaign"] = campaign_to_dict(db, camp, include_watches=True)
    return res


@router.post("/campaigns/{campaign_id}/pause")
def pause_campaign(campaign_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    camp = _get_campaign_or_404(db, campaign_id)
    camp.is_paused = True
    sched = get_scheduler()
    for w in db.query(Watch).filter_by(campaign_id=camp.id).all():
        w.is_paused = True
        w.status = "PAUSED"
        sched.remove_watch(w.id)
    db.commit()
    return campaign_to_dict(db, camp, include_watches=True)


@router.post("/campaigns/{campaign_id}/resume")
def resume_campaign(campaign_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    camp = _get_campaign_or_404(db, campaign_id)
    camp.is_paused = False
    sched = get_scheduler()
    for w in db.query(Watch).filter_by(campaign_id=camp.id).all():
        w.is_paused = False
        w.status = w.last_known_status or "WAITING"
        sched.schedule_watch(w.id, w.interval_seconds, is_paused=False)
    db.commit()
    return campaign_to_dict(db, camp, include_watches=True)


@router.post("/campaigns/{campaign_id}/check-all")
async def check_all_campaign_theatres(campaign_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    _get_campaign_or_404(db, campaign_id)
    watch_ids = [w.id for w in db.query(Watch).filter_by(campaign_id=campaign_id).all()]
    results = await asyncio.gather(*(run_watch_check(wid, manual=True) for wid in watch_ids))
    return {"ok": True, "checked": len(watch_ids), "results": results}


@router.delete("/campaigns/{campaign_id}")
def delete_campaign(campaign_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    camp = _get_campaign_or_404(db, campaign_id)
    sched = get_scheduler()
    for w in db.query(Watch).filter_by(campaign_id=camp.id).all():
        sched.remove_watch(w.id)
    db.delete(camp)
    db.commit()
    return {"ok": True, "deleted_id": campaign_id}
