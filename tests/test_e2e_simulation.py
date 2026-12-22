"""Full 10-step End-to-End Simulation required by Section 12.

Steps verified:
1. Create a monitoring watch.
2. Simulate a sold-out screening.
3. Simulate a screening becoming available (seats K17, K18).
4. Detect the availability change.
5. Trigger ntfy notification.
6. Trigger email notification.
7. Verify the BookMyShow action URL.
8. Confirm duplicate alerts are prevented.
9. Restart the application (dispose DB, recreate FastAPI app).
10. Confirm the watchlist and notification history persist across restart.
"""

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import dispose_db
from backend.main import create_app
from backend.notifications.ntfy import NotificationResult


def test_full_10_step_e2e_simulation(temp_env: Path):
    seat_url = "https://in.bookmyshow.com/movies/HYD/seat-layout/ET00491771/AAAC/1007/20261225"
    ntfy_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="ntfy", status="SENT"))
    email_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="email", status="SENT"))

    # --- Run #1 ---
    app1 = create_app()
    with TestClient(app1) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-strong-pass-123"},
        ).status_code == 200

        # Step 1: Create monitoring watch
        create_resp = client.post(
            "/api/watches",
            json={
                "primary_url": seat_url,
                "seat_layout_url": seat_url,
                "movie_name": "Avengers",
                "theatre_name": "AAA Cinemas",
                "screen_number": "7",
                "show_date": "2026-12-25",
                "showtime": "07:30 PM",
                "preferred_row": "K",
                "seat_range_start": 10,
                "seat_range_end": 25,
                "min_consecutive_seats": 2,
                "interval_seconds": 120,
            },
        )
        assert create_resp.status_code == 201
        watch_id = create_resp.json()["id"]

        with (
            patch("backend.notifications.dispatcher.send_ntfy_notification", ntfy_mock),
            patch("backend.notifications.dispatcher.send_email_notification", email_mock),
        ):
            # Step 2: Simulate sold-out screening
            s_out = client.post(f"/api/watches/{watch_id}/simulate", json={"scenario": "sold_out"})
            assert s_out.status_code == 200
            assert s_out.json()["status"] == "SOLD_OUT"
            assert s_out.json()["is_simulated"] is True
            assert ntfy_mock.await_count == 0
            assert email_mock.await_count == 0

            # Step 3 & 4: Simulate screening becoming available with K17, K18
            avail = client.post(
                f"/api/watches/{watch_id}/simulate",
                json={"scenario": "available_seats", "available_seats": ["K17", "K18"]},
            )
            assert avail.status_code == 200
            body = avail.json()
            assert body["status"] == "AVAILABLE"
            assert body["matched_seats"] == ["K17", "K18"]
            assert "SEAT_MATCH" in body["events_triggered"]
            assert "REOPENED" in body["events_triggered"]

            # Step 5 & 6: Verify ntfy & email notifications triggered
            assert ntfy_mock.await_count >= 1
            assert email_mock.await_count >= 1
            ntfy_sent_before = ntfy_mock.await_count
            email_sent_before = email_mock.await_count

            # Step 7: Verify exact BookMyShow action URL passed to both channels
            assert ntfy_mock.call_args.kwargs["action_url"] == seat_url
            assert email_mock.call_args.kwargs["action_url"] == seat_url

            # Step 8: Repeat identical state -> confirm duplicates are prevented
            dup = client.post(
                f"/api/watches/{watch_id}/simulate",
                json={"scenario": "available_seats", "available_seats": ["K17", "K18"]},
            )
            assert dup.status_code == 200
            assert ntfy_mock.await_count == ntfy_sent_before
            assert email_mock.await_count == email_sent_before

    # Step 9: Simulate full application restart (dispose engine + recreate app)
    dispose_db()
    get_settings.cache_clear()
    app2 = create_app()
    with TestClient(app2) as client2:
        assert client2.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-strong-pass-123"},
        ).status_code == 200

        # Step 10: Confirm watchlist & notification history persist across restart
        watches = client2.get("/api/watches").json()
        assert len(watches) == 1
        assert watches[0]["id"] == watch_id
        assert watches[0]["movie_name"] == "Avengers"
        assert watches[0]["status"] == "AVAILABLE"
        assert watches[0]["matched_seats"] == ["K17", "K18"]
        assert watches[0]["action_url"] == seat_url

        detail = client2.get(f"/api/watches/{watch_id}").json()
        assert len(detail["notification_history"]) >= 2
        assert any(n["channel"] == "ntfy" and n["action_url"] == seat_url for n in detail["notification_history"])
        assert any(n["channel"] == "email" and n["action_url"] == seat_url for n in detail["notification_history"])
        assert all(n["is_simulated"] is True for n in detail["notification_history"])

        # Also confirm deduplication still holds AFTER restart!
        with (
            patch("backend.notifications.dispatcher.send_ntfy_notification", ntfy_mock),
            patch("backend.notifications.dispatcher.send_email_notification", email_mock),
        ):
            after_restart_dup = client2.post(
                f"/api/watches/{watch_id}/simulate",
                json={"scenario": "available_seats", "available_seats": ["K17", "K18"]},
            )
            assert after_restart_dup.status_code == 200
            assert ntfy_mock.await_count == ntfy_sent_before
            assert email_mock.await_count == email_sent_before
