"""Tests for auth protection, watch CRUD, error handling, and secret masking."""

from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.monitors.fetcher import FetchResult


def test_health_is_public_and_api_requires_auth(client: TestClient):
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"

    # Unauthenticated access to protected endpoints must fail closed
    assert client.get("/api/watches").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/overview").status_code == 401


def test_watch_crud_pause_resume_and_delete(auth_client: TestClient):
    create_resp = auth_client.post(
        "/api/watches",
        json={
            "primary_url": "https://in.bookmyshow.com/movies/HYD/seat-layout/ET00491771/PRHN/259279/20261225",
            "movie_name": "Avengers",
            "theatre_name": "AAA Cinemas",
            "screen_number": "7",
            "showtime": "07:30 PM",
            "preferred_row": "K",
            "seat_range_start": 10,
            "seat_range_end": 25,
            "min_consecutive_seats": 2,
            "interval_seconds": 120,
        },
    )
    assert create_resp.status_code == 201
    w = create_resp.json()
    wid = w["id"]
    assert w["url_type"] == "seat_layout"
    assert w["event_code"] == "ET00491771"
    assert w["show_date"] == "2026-12-25"

    # Reject invalid / SSRF URL
    bad_resp = auth_client.post(
        "/api/watches",
        json={"primary_url": "https://evil.example.com/movie"},
    )
    assert bad_resp.status_code == 422

    # Edit
    upd = auth_client.put(f"/api/watches/{wid}", json={"min_consecutive_seats": 3, "interval_seconds": 180})
    assert upd.status_code == 200
    assert upd.json()["min_consecutive_seats"] == 3
    assert upd.json()["interval_seconds"] == 180

    # Pause & Resume
    p = auth_client.post(f"/api/watches/{wid}/pause")
    assert p.status_code == 200 and p.json()["status"] == "PAUSED"
    r = auth_client.post(f"/api/watches/{wid}/resume")
    assert r.status_code == 200 and r.json()["is_paused"] is False

    # Settings secrets are masked
    s_resp = auth_client.get("/api/settings")
    assert s_resp.status_code == 200
    assert s_resp.json()["smtp_password"] == "********"

    # Delete
    d = auth_client.delete(f"/api/watches/{wid}")
    assert d.status_code == 200
    assert auth_client.get(f"/api/watches/{wid}").status_code == 404


def test_failed_waf_check_reports_error_not_false_availability(auth_client: TestClient):
    create_resp = auth_client.post(
        "/api/watches",
        json={
            "primary_url": "https://in.bookmyshow.com/hyderabad/movies/avengers/ET00491771",
            "movie_name": "Avengers",
        },
    )
    wid = create_resp.json()["id"]

    blocked = FetchResult(
        ok=False,
        method="httpx",
        url="https://in.bookmyshow.com/hyderabad/movies/avengers/ET00491771",
        http_status=403,
        error_code="WAF_BLOCKED",
        error_message="Cloudflare HTTP 403 blocked automated access.",
        duration_ms=120,
    )
    with patch("backend.services.monitor_service.fetch_bms_page", AsyncMock(return_value=blocked)):
        chk = auth_client.post(f"/api/watches/{wid}/check")
    assert chk.status_code == 200
    assert chk.json()["ok"] is False
    assert chk.json()["status"] == "ERROR"
    assert chk.json()["error_code"] == "WAF_BLOCKED"

    detail = auth_client.get(f"/api/watches/{wid}").json()
    assert detail["watch"]["status"] == "ERROR"
    assert detail["watch"]["last_error_code"] == "WAF_BLOCKED"
    assert len(detail["check_history"]) == 1
    assert detail["check_history"][0]["success"] is False
