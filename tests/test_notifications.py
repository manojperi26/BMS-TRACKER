"""Tests for ntfy push payload and SMTP email notification formatting."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.notifications.email_notifier import build_email_message, send_email_notification
from backend.notifications.ntfy import build_ntfy_request, send_ntfy_notification


def test_ntfy_request_headers_and_action_button():
    seat_url = "https://in.bookmyshow.com/movies/HYD/seat-layout/ET00491771/PRHN/259279/20261225"
    endpoint, headers, body = build_ntfy_request(
        server_url="https://ntfy.sh",
        topic="bms-test-topic-xyz",
        title="Avengers — SEAT_AVAILABLE",
        message="Seats K17, K18 available",
        priority=5,
        action_url=seat_url,
        tags=["ticket"],
        token="secret-tok",
    )
    assert endpoint == "https://ntfy.sh/bms-test-topic-xyz"
    assert headers["Priority"] == "5"
    assert headers["Actions"] == f"view, Open in BookMyShow, {seat_url}"
    assert headers["Click"] == seat_url
    assert headers["Authorization"] == "Bearer secret-tok"
    assert b"K17, K18" in body


@pytest.mark.asyncio
async def test_send_ntfy_mocked():
    mock_resp = MagicMock(status_code=200, text="ok")
    mock_client = AsyncMock()
    mock_client.post.return_value = mock_resp
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = None

    with patch("backend.notifications.ntfy.httpx.AsyncClient", return_value=mock_client):
        res = await send_ntfy_notification(
            server_url="https://ntfy.sh",
            topic="bms-test-topic",
            title="Test",
            message="Hello",
            priority=5,
            action_url="https://in.bookmyshow.com/",
        )
    assert res.ok is True
    assert res.status == "SENT"
    mock_client.post.assert_awaited_once()


def test_email_message_contains_required_fields():
    msg = build_email_message(
        from_email="alerts@example.com",
        to_email="user@example.com",
        subject="Avengers — SEAT_AVAILABLE",
        movie_name="Avengers",
        theatre_name="AAA Cinemas",
        screen_number="7",
        show_date="2026-12-25",
        showtime_ist="07:30 PM",
        availability_type="SEAT_AVAILABLE",
        verified_seats=["K17", "K18"],
        conditions_text="Row K | Seats 10-25 | Min 2 consecutive",
        action_url="https://in.bookmyshow.com/movies/HYD/seat-layout/ET1/AAA/99/20261225",
        detected_at_ist="25 Dec 2026, 05:00:00 PM IST",
    )
    assert msg["To"] == "user@example.com"
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "Avengers" in body
    assert "AAA Cinemas" in body
    assert "Screen: 7" in body
    assert "K17, K18" in body
    assert "seat-layout" in body


@pytest.mark.asyncio
async def test_send_email_mocked():
    with patch("backend.notifications.email_notifier._send_smtp_sync") as mock_smtp:
        res = await send_email_notification(
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_username="alerts@example.com",
            smtp_password="secret",
            from_email="alerts@example.com",
            to_email="user@example.com",
            subject="Alert",
            movie_name="Avengers",
            theatre_name="AAA Cinemas",
            screen_number="7",
            show_date="2026-12-25",
            showtime_ist="07:30 PM",
            availability_type="SEAT_AVAILABLE",
            verified_seats=["K17", "K18"],
            conditions_text="Row K",
            action_url="https://in.bookmyshow.com/",
            detected_at_ist="25 Dec 2026, 05:00 PM IST",
        )
    assert res.ok is True
    assert res.status == "SENT"
    mock_smtp.assert_called_once()
