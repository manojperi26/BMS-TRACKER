"""Tests for availability detectors, reopening logic, and deduplication."""

from unittest.mock import AsyncMock, patch

import pytest

from backend.database import db_session
from backend.models.db_models import NotificationHistory, Watch
from backend.models.schemas import WatchCreate
from backend.services.dedup import compute_event_key, is_duplicate_notification
from backend.services.monitor_service import run_simulated_check
from backend.services.watch_service import create_watch


def test_event_key_stability_and_reopen_cycle():
    k1 = compute_event_key(1, "Avengers", "AAA Cinemas", "7", "2026-12-25", "07:30 PM", "SEAT_AVAILABLE", ["K18", "K17"], 0)
    k2 = compute_event_key(1, "avengers", "aaa cinemas", "7", "2026-12-25", "07:30 PM", "seat_available", ["K17", "K18"], 0)
    k3 = compute_event_key(1, "Avengers", "AAA Cinemas", "7", "2026-12-25", "07:30 PM", "SEAT_AVAILABLE", ["K17", "K18"], 1)
    assert k1 == k2  # order/case normalized
    assert k1 != k3  # genuine reopening cycle produces new key


@pytest.mark.asyncio
async def test_sold_out_reopening_and_dedup(initialized_db):
    from backend.notifications.ntfy import NotificationResult

    with db_session() as s:
        w = create_watch(
            s,
            WatchCreate(
                primary_url="https://in.bookmyshow.com/movies/HYD/seat-layout/ET00491771/AAAC/1001/20261225",
                movie_name="Avengers",
                theatre_name="AAA Cinemas",
                screen_number="7",
                show_date="2026-12-25",
                showtime="07:30 PM",
                preferred_row="K",
                seat_range_start=10,
                seat_range_end=25,
                min_consecutive_seats=2,
            ),
        )
        watch_id = w.id

    ntfy_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="ntfy", status="SENT"))
    email_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="email", status="SENT"))

    with (
        patch("backend.notifications.dispatcher.send_ntfy_notification", ntfy_mock),
        patch("backend.notifications.dispatcher.send_email_notification", email_mock),
    ):
        # 1. Sold out -> no alert
        r1 = await run_simulated_check(watch_id, "sold_out")
        assert r1["status"] == "SOLD_OUT"
        assert ntfy_mock.await_count == 0

        # 2. Reopened with K17, K18 -> alerts triggered!
        r2 = await run_simulated_check(watch_id, "available_seats", available_seats=["K17", "K18"])
        assert r2["status"] == "AVAILABLE"
        assert r2["matched_seats"] == ["K17", "K18"]
        assert ntfy_mock.await_count >= 1
        assert email_mock.await_count >= 1
        first_ntfy_count = ntfy_mock.await_count

        # 3. Same state repeated -> deduplicated, zero extra alerts
        r3 = await run_simulated_check(watch_id, "available_seats", available_seats=["K17", "K18"])
        assert r3["status"] == "AVAILABLE"
        assert ntfy_mock.await_count == first_ntfy_count

        # 4. Sells out again, then reopens -> NEW alert fires!
        await run_simulated_check(watch_id, "sold_out")
        r5 = await run_simulated_check(watch_id, "available_seats", available_seats=["K17", "K18"])
        assert r5["status"] == "AVAILABLE"
        assert ntfy_mock.await_count > first_ntfy_count

    with db_session() as s:
        count = s.query(NotificationHistory).filter_by(watch_id=watch_id, status="SENT").count()
        assert count >= 4
        key = s.query(NotificationHistory).filter_by(watch_id=watch_id, channel="ntfy").first().event_key
        assert is_duplicate_notification(s, key, "ntfy") is True
