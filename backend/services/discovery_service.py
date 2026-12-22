"""City-wide theatre discovery & multi-theatre movie campaign service."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.db_models import CityCampaign, DiscoveredTheatre, NotificationHistory, Watch
from backend.models.schemas import CityCampaignCreate, ManualTheatreRequest
from backend.monitors.cities import BmsCity, get_city
from backend.monitors.theatre_discovery import (
    DiscoveredTheatreData,
    TheatreDiscoveryResult,
    build_simulated_city_theatres,
    discover_theatres_live,
    normalize_theatre_key,
)
from backend.monitors.url_parser import parse_bms_url
from backend.services.settings_service import get_effective_settings
from backend.services.watch_service import watch_to_dict

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def theatre_to_dict(t: DiscoveredTheatre) -> dict[str, Any]:
    return {
        "id": t.id,
        "city_slug": t.city_slug,
        "city_code": t.city_code,
        "city_name": t.city_name,
        "venue_code": t.venue_code,
        "theatre_name": t.theatre_name,
        "location": t.location,
        "cinema_url": t.cinema_url,
        "is_supported": t.is_supported,
        "support_note": t.support_note,
        "source": t.source,
        "is_simulated": t.is_simulated,
        "is_active": t.is_active,
        "discovered_at": t.discovered_at,
        "last_seen_at": t.last_seen_at,
    }


def _upsert_discovered_theatres(
    session: Session,
    city: BmsCity,
    items: list[DiscoveredTheatreData],
) -> tuple[list[DiscoveredTheatre], int, int]:
    """Upsert discovered theatres into SQLite without creating duplicates.

    Returns (all_upserted_rows, newly_added_count, updated_count).
    """
    now = _utcnow()
    upserted: list[DiscoveredTheatre] = []
    added = 0
    updated = 0

    for item in items:
        key = normalize_theatre_key(item.venue_code, item.theatre_name)
        existing = (
            session.query(DiscoveredTheatre)
            .filter_by(city_slug=city.slug, normalized_key=key)
            .first()
        )
        if existing:
            existing.theatre_name = item.theatre_name or existing.theatre_name
            if item.location:
                existing.location = item.location
            if item.cinema_url:
                existing.cinema_url = item.cinema_url
            if item.venue_code:
                existing.venue_code = item.venue_code
            existing.is_supported = item.is_supported
            existing.support_note = item.support_note
            existing.source = item.source or existing.source
            existing.is_simulated = item.is_simulated
            existing.is_active = True
            existing.last_seen_at = now
            upserted.append(existing)
            updated += 1
        else:
            row = DiscoveredTheatre(
                city_slug=city.slug,
                city_code=city.code,
                city_name=city.name,
                normalized_key=key,
                venue_code=item.venue_code,
                theatre_name=item.theatre_name,
                location=item.location,
                cinema_url=item.cinema_url,
                is_supported=item.is_supported,
                support_note=item.support_note,
                source=item.source or "live-bms-html",
                is_simulated=item.is_simulated,
                is_active=True,
                discovered_at=now,
                last_seen_at=now,
            )
            session.add(row)
            session.flush()
            upserted.append(row)
            added += 1

    session.flush()
    return upserted, added, updated


def _build_theatre_target_url(theatre: DiscoveredTheatre, show_date: str) -> str:
    """Append YYYYMMDD to a cinema buytickets URL if a specific date is requested."""
    base = (theatre.cinema_url or "").strip().rstrip("/")
    if not base:
        return ""
    if show_date and "/buytickets/" in base:
        ymd = show_date.replace("-", "")
        if len(ymd) == 8 and ymd.isdigit() and not base.endswith(ymd):
            return f"{base}/{ymd}"
    return base


def _create_watch_for_theatre(
    session: Session,
    campaign: CityCampaign,
    theatre: DiscoveredTheatre,
) -> Watch | None:
    """Create an independent Watch row for (campaign, theatre) if not already enrolled."""
    if not theatre.is_supported or not theatre.cinema_url:
        return None

    existing = (
        session.query(Watch)
        .filter_by(campaign_id=campaign.id, theatre_id=theatre.id)
        .first()
    )
    if existing:
        return None

    target_url = _build_theatre_target_url(theatre, campaign.show_date)
    watch = Watch(
        name=f"{campaign.movie_name} @ {theatre.theatre_name}"[:200],
        campaign_id=campaign.id,
        theatre_id=theatre.id,
        primary_url=target_url,
        url_type="theatre",
        movie_url=campaign.movie_url,
        theatre_url=target_url,
        movie_name=campaign.movie_name,
        theatre_name=theatre.theatre_name,
        screen_number=campaign.preferred_screen,
        city=campaign.city_code or campaign.city_name,
        event_code=campaign.event_code,
        venue_code=theatre.venue_code,
        show_date=campaign.show_date,
        showtime=campaign.preferred_showtime,
        preferred_row=campaign.preferred_row,
        seat_range_start=campaign.seat_range_start,
        seat_range_end=campaign.seat_range_end,
        min_consecutive_seats=campaign.min_consecutive_seats,
        interval_seconds=campaign.interval_seconds,
        is_active=True,
        is_paused=campaign.is_paused,
        is_simulated=campaign.is_simulated or theatre.is_simulated,
        status="PAUSED" if campaign.is_paused else "WAITING",
        last_known_status="WAITING",
    )
    session.add(watch)
    session.flush()
    return watch


def enroll_new_theatres_into_campaigns(
    session: Session,
    city_slug: str,
    theatres: list[DiscoveredTheatre],
    specific_campaign_id: int | None = None,
) -> list[Watch]:
    """Automatically add newly discovered supported theatres to eligible active campaigns."""
    q = session.query(CityCampaign).filter(
        CityCampaign.city_slug == city_slug,
        CityCampaign.is_active.is_(True),
        CityCampaign.auto_add_new_theatres.is_(True),
    )
    if specific_campaign_id is not None:
        q = q.filter(CityCampaign.id == specific_campaign_id)
    campaigns = q.all()

    created_watches: list[Watch] = []
    for campaign in campaigns:
        for theatre in theatres:
            if not theatre.is_supported:
                continue
            w = _create_watch_for_theatre(session, campaign, theatre)
            if w:
                created_watches.append(w)
    return created_watches


async def run_city_discovery(
    session: Session,
    city_slug: str,
    simulate: bool = False,
    simulate_include_extra: bool = False,
    enroll_campaign_id: int | None = None,
) -> dict[str, Any]:
    """Discover theatres for a city, persist deduplicated rows, and auto-enroll new ones."""
    city = get_city(city_slug)
    if not city:
        raise ValueError(f"Unknown city slug '{city_slug}'.")

    env = get_settings()
    result: TheatreDiscoveryResult
    if simulate:
        if not env.enable_simulator:
            raise ValueError("Simulator mode is disabled (ENABLE_SIMULATOR=false).")
        result = build_simulated_city_theatres(city, include_extra=simulate_include_extra)
    else:
        cfg = get_effective_settings(session)
        fetch_mode = str(cfg.get("fetch_mode") or env.fetch_mode)
        result = await discover_theatres_live(
            city=city,
            fetch_mode=fetch_mode,
            playwright_enabled=env.playwright_enabled,
            playwright_headless=env.playwright_headless,
            timeout_seconds=env.request_timeout_seconds,
        )

    now = _utcnow()
    if not result.ok:
        # Update matching campaign error metadata cleanly without inventing theatres
        if enroll_campaign_id is not None:
            camp = session.get(CityCampaign, enroll_campaign_id)
            if camp:
                camp.last_discovery_at = now
                camp.last_discovery_error = f"[{result.error_code}] {result.error_message}"
        return {
            "ok": False,
            "city": city.to_dict(),
            "added": 0,
            "updated": 0,
            "total_found": 0,
            "new_watches_created": [],
            "error_code": result.error_code,
            "error_message": result.error_message,
            "is_simulated": result.is_simulated,
            "theatres": [
                theatre_to_dict(t)
                for t in session.query(DiscoveredTheatre)
                .filter_by(city_slug=city.slug)
                .order_by(DiscoveredTheatre.theatre_name)
                .all()
            ],
        }

    upserted, added, updated = _upsert_discovered_theatres(session, city, result.theatres)
    new_watches = enroll_new_theatres_into_campaigns(
        session, city.slug, upserted, specific_campaign_id=enroll_campaign_id
    )

    if enroll_campaign_id is not None:
        camp = session.get(CityCampaign, enroll_campaign_id)
        if camp:
            camp.last_discovery_at = now
            camp.last_discovery_error = ""

    return {
        "ok": True,
        "city": city.to_dict(),
        "added": added,
        "updated": updated,
        "total_found": len(result.theatres),
        "new_watch_ids": [w.id for w in new_watches],
        "new_watches_created": [watch_to_dict(w) for w in new_watches],
        "fetch_method": result.fetch_method,
        "is_simulated": result.is_simulated,
        "theatres": [
            theatre_to_dict(t)
            for t in session.query(DiscoveredTheatre)
            .filter_by(city_slug=city.slug)
            .order_by(DiscoveredTheatre.theatre_name)
            .all()
        ],
    }


def add_manual_theatre(session: Session, payload: ManualTheatreRequest) -> DiscoveredTheatre:
    """Persist a user-supplied real BookMyShow cinema/theatre URL without duplicates."""
    city = get_city(payload.city_slug)
    if not city:
        raise ValueError(f"Unknown city slug '{payload.city_slug}'.")

    parsed = parse_bms_url(payload.cinema_url)
    name = (payload.theatre_name or parsed.theatre_name or "").strip()
    if not name:
        raise ValueError("Please provide a theatre name or a valid BookMyShow cinema URL.")

    item = DiscoveredTheatreData(
        venue_code=parsed.venue_code,
        theatre_name=name,
        location=payload.location.strip(),
        cinema_url=parsed.url,
        is_supported=True,
        support_note="" if parsed.venue_code else "Added manually without venue code; verify showtime page.",
        source="manual-url",
        is_simulated=False,
    )
    rows, _, _ = _upsert_discovered_theatres(session, city, [item])
    return rows[0]


def create_campaign(session: Session, payload: CityCampaignCreate) -> tuple[CityCampaign, list[Watch], list[dict[str, Any]]]:
    """Create a persistent city-wide campaign and spawn one independent Watch per supported theatre."""
    city = get_city(payload.city_slug)
    if not city:
        raise ValueError(f"Unknown city slug '{payload.city_slug}'.")

    event_code = ""
    if payload.movie_url:
        parsed_movie = parse_bms_url(payload.movie_url)
        event_code = parsed_movie.event_code

    theatres = (
        session.query(DiscoveredTheatre)
        .filter(
            DiscoveredTheatre.id.in_(set(payload.theatre_ids)),
            DiscoveredTheatre.city_slug == city.slug,
        )
        .all()
    )
    if not theatres:
        raise ValueError("No valid discovered theatres matched the selected theatre IDs.")

    any_sim = any(t.is_simulated for t in theatres)
    campaign_name = payload.name.strip() or f"{payload.movie_name.strip()} — {city.name}"
    campaign = CityCampaign(
        name=campaign_name[:255],
        city_slug=city.slug,
        city_code=city.code,
        city_name=city.name,
        movie_name=payload.movie_name.strip(),
        movie_url=payload.movie_url,
        event_code=event_code,
        show_date=payload.show_date.strip(),
        preferred_screen=payload.preferred_screen.strip(),
        preferred_showtime=payload.preferred_showtime.strip(),
        preferred_row=payload.preferred_row,
        seat_range_start=payload.seat_range_start,
        seat_range_end=payload.seat_range_end,
        min_consecutive_seats=payload.min_consecutive_seats,
        interval_seconds=payload.interval_seconds,
        auto_add_new_theatres=payload.auto_add_new_theatres,
        is_active=True,
        is_paused=False,
        is_simulated=any_sim,
    )
    session.add(campaign)
    session.flush()

    created_watches: list[Watch] = []
    skipped_unsupported: list[dict[str, Any]] = []
    for t in theatres:
        if not t.is_supported:
            skipped_unsupported.append(
                {
                    "theatre_id": t.id,
                    "theatre_name": t.theatre_name,
                    "reason": t.support_note or "Theatre does not support automated monitoring.",
                }
            )
            continue
        w = _create_watch_for_theatre(session, campaign, t)
        if w:
            created_watches.append(w)

    if not created_watches:
        session.delete(campaign)
        session.flush()
        raise ValueError("None of the selected theatres support monitoring.")

    return campaign, created_watches, skipped_unsupported


def campaign_to_dict(session: Session, campaign: CityCampaign, include_watches: bool = False) -> dict[str, Any]:
    watches = (
        session.query(Watch)
        .filter_by(campaign_id=campaign.id)
        .order_by(Watch.theatre_name)
        .all()
    )
    available_count = sum(1 for w in watches if w.status == "AVAILABLE")
    sold_out_count = sum(1 for w in watches if w.status == "SOLD_OUT")
    error_count = sum(1 for w in watches if w.status == "ERROR")
    paused_count = sum(1 for w in watches if w.is_paused)
    waiting_count = sum(1 for w in watches if w.status == "WAITING")
    watch_ids = [w.id for w in watches]
    notif_count = 0
    if watch_ids:
        notif_count = (
            session.query(NotificationHistory)
            .filter(
                NotificationHistory.watch_id.in_(watch_ids),
                NotificationHistory.status == "SENT",
            )
            .count()
        )

    out: dict[str, Any] = {
        "id": campaign.id,
        "name": campaign.name,
        "city_slug": campaign.city_slug,
        "city_code": campaign.city_code,
        "city_name": campaign.city_name,
        "movie_name": campaign.movie_name,
        "movie_url": campaign.movie_url,
        "event_code": campaign.event_code,
        "show_date": campaign.show_date,
        "preferred_screen": campaign.preferred_screen,
        "preferred_showtime": campaign.preferred_showtime,
        "preferred_row": campaign.preferred_row,
        "seat_range_start": campaign.seat_range_start,
        "seat_range_end": campaign.seat_range_end,
        "min_consecutive_seats": campaign.min_consecutive_seats,
        "interval_seconds": campaign.interval_seconds,
        "auto_add_new_theatres": campaign.auto_add_new_theatres,
        "is_active": campaign.is_active,
        "is_paused": campaign.is_paused,
        "is_simulated": campaign.is_simulated,
        "last_discovery_at": campaign.last_discovery_at,
        "last_discovery_error": campaign.last_discovery_error,
        "theatre_count": len(watches),
        "available_count": available_count,
        "sold_out_count": sold_out_count,
        "waiting_count": waiting_count,
        "error_count": error_count,
        "paused_count": paused_count,
        "notifications_sent": notif_count,
        "created_at": campaign.created_at,
        "updated_at": campaign.updated_at,
    }
    if include_watches:
        out["watches"] = [watch_to_dict(w) for w in watches]
    return out


def list_campaigns(session: Session) -> list[dict[str, Any]]:
    rows = session.query(CityCampaign).order_by(desc(CityCampaign.updated_at), desc(CityCampaign.id)).all()
    return [campaign_to_dict(session, c, include_watches=True) for c in rows]
