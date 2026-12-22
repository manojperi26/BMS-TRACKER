"""Tests for Automatic City-Wide Theatre Discovery & multi-theatre campaigns."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import dispose_db
from backend.main import create_app
from backend.monitors.theatre_discovery import TheatreDiscoveryResult, parse_bms_cinemas_html_and_json
from backend.notifications.ntfy import NotificationResult


def test_city_search_directory(auth_client: TestClient):
    all_cities = auth_client.get("/api/discovery/cities").json()
    assert len(all_cities) >= 20
    hyd = auth_client.get("/api/discovery/cities?q=hyder").json()
    assert len(hyd) == 1
    assert hyd[0]["slug"] == "hyderabad"
    assert hyd[0]["code"] == "HYD"


def test_parse_bms_cinemas_html_and_json_deduplicates():
    html = """
    <html><body>
      <a href="/cinemas/hyderabad/aaa-cinemas/buytickets/AAAC/20261225">AAA Cinemas</a>
      <a href="/cinemas/hyderabad/aaa-cinemas/buytickets/AAAC">AAA Cinemas</a>
      <a href="/cinemas/hyderabad/amb-cinemas/buytickets/AMBG" data-subregion="Gachibowli">AMB Cinemas</a>
    </body></html>
    """
    theatres = parse_bms_cinemas_html_and_json(html, city_slug="hyderabad")
    assert len(theatres) == 2
    codes = {t.venue_code for t in theatres}
    assert codes == {"AAAC", "AMBG"}
    amb = next(t for t in theatres if t.venue_code == "AMBG")
    assert amb.location == "Gachibowli"
    assert amb.is_supported is True

    # JSON venue payload with closed theatre flagged unsupported
    json_payload = {
        "venues": [
            {"VenueCode": "PRHN", "VenueName": "Prasads Multiplex", "VenueAddress": "Necklace Road"},
            {"VenueCode": "OLD1", "VenueName": "Old Talkies", "VenueStatus": "closed"},
        ]
    }
    j_theatres = parse_bms_cinemas_html_and_json("", "hyderabad", captured_json_payloads=[json_payload])
    assert len(j_theatres) == 2
    old = next(t for t in j_theatres if t.venue_code == "OLD1")
    assert old.is_supported is False
    assert "closed" in old.support_note.lower()


def test_waf_block_invents_zero_theatres(auth_client: TestClient):
    blocked_res = TheatreDiscoveryResult(
        ok=False,
        city_slug="hyderabad",
        fetch_method="httpx",
        http_status=403,
        error_code="WAF_BLOCKED",
        error_message="Cloudflare HTTP 403 blocked automated access. No theatre names were invented.",
    )
    with patch("backend.services.discovery_service.discover_theatres_live", AsyncMock(return_value=blocked_res)):
        resp = auth_client.post("/api/discovery/theatres/discover", json={"city_slug": "hyderabad"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert data["error_code"] == "WAF_BLOCKED"
    assert data["theatres"] == []


def test_manual_theatre_addition_and_deduplication(auth_client: TestClient):
    url = "https://in.bookmyshow.com/cinemas/hyderabad/aaa-cinemas/buytickets/AAAC"
    r1 = auth_client.post(
        "/api/discovery/theatres/manual",
        json={"city_slug": "hyderabad", "cinema_url": url, "location": "Ameerpet"},
    )
    assert r1.status_code == 201
    t1 = r1.json()
    assert t1["venue_code"] == "AAAC"

    # Re-adding same URL updates rather than duplicating
    r2 = auth_client.post(
        "/api/discovery/theatres/manual",
        json={"city_slug": "hyderabad", "cinema_url": url, "location": "Ameerpet, Hyderabad"},
    )
    assert r2.status_code == 201
    assert r2.json()["id"] == t1["id"]

    # Reject non-BMS URL (SSRF protection)
    bad = auth_client.post(
        "/api/discovery/theatres/manual",
        json={"city_slug": "hyderabad", "cinema_url": "https://evil.example.com/cinemas/x"},
    )
    assert bad.status_code == 422


def test_full_city_discovery_campaign_auto_enroll_and_restart_persistence(temp_env: Path):
    ntfy_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="ntfy", status="SENT"))
    email_mock = AsyncMock(return_value=NotificationResult(ok=True, channel="email", status="SENT"))

    app1 = create_app()
    with TestClient(app1) as client:
        assert client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-strong-pass-123"},
        ).status_code == 200

        # 1. Discover theatres in Hyderabad (explicit simulated fixture: 2 supported + 1 unsupported)
        disc1 = client.post(
            "/api/discovery/theatres/discover",
            json={"city_slug": "hyderabad", "simulate": True, "simulate_include_extra": False},
        ).json()
        assert disc1["ok"] is True
        assert disc1["is_simulated"] is True
        assert disc1["added"] == 3
        assert len(disc1["theatres"]) == 3

        # Re-discovering same list must NOT duplicate theatres
        disc_dup = client.post(
            "/api/discovery/theatres/discover",
            json={"city_slug": "hyderabad", "simulate": True, "simulate_include_extra": False},
        ).json()
        assert disc_dup["added"] == 0
        assert len(disc_dup["theatres"]) == 3

        # 2. Search/filter theatres
        filtered = client.get("/api/discovery/theatres?city_slug=hyderabad&q=Multiplex").json()
        assert len(filtered) == 1

        # 3. Select ALL theatres (including unsupported one) & start movie monitoring campaign
        all_ids = [t["id"] for t in disc1["theatres"]]
        camp_resp = client.post(
            "/api/discovery/campaigns",
            json={
                "city_slug": "hyderabad",
                "theatre_ids": all_ids,
                "movie_name": "Avengers",
                "show_date": "2026-12-25",
                "preferred_screen": "7",
                "preferred_showtime": "07:30 PM",
                "preferred_row": "K",
                "seat_range_start": 10,
                "seat_range_end": 25,
                "min_consecutive_seats": 2,
                "interval_seconds": 120,
                "auto_add_new_theatres": True,
            },
        )
        assert camp_resp.status_code == 201
        camp = camp_resp.json()
        camp_id = camp["id"]
        # Unsupported theatre cleanly skipped & reported
        assert camp["theatre_count"] == 2
        assert len(camp["skipped_unsupported"]) == 1

        # 4. Trigger independent availability across both theatres -> separate alerts per theatre!
        watch_ids = [w["id"] for w in camp["watches"]]
        with (
            patch("backend.notifications.dispatcher.send_ntfy_notification", ntfy_mock),
            patch("backend.notifications.dispatcher.send_email_notification", email_mock),
        ):
            for wid in watch_ids:
                r = client.post(
                    f"/api/watches/{wid}/simulate",
                    json={"scenario": "available_seats", "available_seats": ["K17", "K18"]},
                )
                assert r.status_code == 200
                assert r.json()["status"] == "AVAILABLE"
                assert r.json()["matched_seats"] == ["K17", "K18"]

            assert ntfy_mock.await_count >= 2
            assert email_mock.await_count >= 2

        # 5. Discover a NEW theatre in a later check -> auto-enrolled without duplicating existing watches!
        disc_new = client.post(
            f"/api/discovery/campaigns/{camp_id}/discover-new",
            json={"simulate": True, "simulate_include_extra": True},
        ).json()
        assert disc_new["ok"] is True
        assert disc_new["added"] == 1
        assert len(disc_new["new_watch_ids"]) == 1
        assert disc_new["campaign"]["theatre_count"] == 3

        # Running discover-new again creates ZERO duplicate watches
        disc_again = client.post(
            f"/api/discovery/campaigns/{camp_id}/discover-new",
            json={"simulate": True, "simulate_include_extra": True},
        ).json()
        assert disc_again["added"] == 0
        assert len(disc_again["new_watch_ids"]) == 0
        assert disc_again["campaign"]["theatre_count"] == 3

    # 6. Full app restart -> verify city theatres, campaign, watches, and notifications persist
    dispose_db()
    get_settings.cache_clear()
    app2 = create_app()
    with TestClient(app2) as client2:
        assert client2.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-strong-pass-123"},
        ).status_code == 200

        theatres_after = client2.get("/api/discovery/theatres?city_slug=hyderabad").json()
        assert len(theatres_after) == 4

        camps_after = client2.get("/api/discovery/campaigns").json()
        assert len(camps_after) == 1
        assert camps_after[0]["id"] == camp_id
        assert camps_after[0]["theatre_count"] == 3
        assert camps_after[0]["available_count"] == 2
        assert camps_after[0]["notifications_sent"] >= 4
