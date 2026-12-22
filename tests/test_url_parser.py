"""Tests for BookMyShow URL parsing and SSRF protection."""

import pytest

from backend.monitors.url_parser import choose_action_url, parse_bms_url
from backend.security import validate_safe_bms_url, validate_safe_ntfy_server_url


def test_parse_movie_url():
    p = parse_bms_url("https://in.bookmyshow.com/hyderabad/movies/avengers-endgame/ET00075628")
    assert p.url_type == "movie"
    assert p.city == "Hyderabad"
    assert p.movie_name == "Avengers Endgame"
    assert p.event_code == "ET00075628"


def test_parse_cinema_buytickets_url():
    p = parse_bms_url(
        "https://in.bookmyshow.com/cinemas/mumbai/maison-inox-jio-world/buytickets/IMJW/20261225"
    )
    assert p.url_type == "theatre"
    assert p.city == "Mumbai"
    assert p.venue_code == "IMJW"
    assert p.show_date == "2026-12-25"


def test_parse_showtime_buytickets_url():
    p = parse_bms_url(
        "https://in.bookmyshow.com/buytickets/avengers-hyd/movie-hyd-ET00491771-MT/20261225"
    )
    assert p.url_type == "showtime"
    assert p.event_code == "ET00491771"
    assert p.show_date == "2026-12-25"


def test_parse_seat_layout_url():
    p = parse_bms_url(
        "https://in.bookmyshow.com/movies/HYD/seat-layout/ET00491771/PRHN/259279/20261225"
    )
    assert p.url_type == "seat_layout"
    assert p.city == "HYD"
    assert p.event_code == "ET00491771"
    assert p.venue_code == "PRHN"
    assert p.session_id == "259279"
    assert p.show_date == "2026-12-25"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://in.bookmyshow.com/movies/HYD/test/ET001",
        "https://evil.example.com/movies/HYD/test/ET001",
        "https://169.254.169.254/latest/meta-data/",
        "https://localhost:8000/api/health",
        "file:///etc/passwd",
        "https://user:pass@in.bookmyshow.com/movies/HYD/test/ET001",
        "https://in.bookmyshow.com:8443/movies/HYD/test/ET001",
        "https://in.bookmyshow.com.evil.com/test",
    ],
)
def test_ssrf_rejects_unsafe_urls(bad_url: str):
    with pytest.raises(ValueError):
        validate_safe_bms_url(bad_url)


def test_ntfy_server_url_blocks_metadata():
    assert validate_safe_ntfy_server_url("https://ntfy.sh/") == "https://ntfy.sh"
    with pytest.raises(ValueError):
        validate_safe_ntfy_server_url("http://169.254.169.254")
    with pytest.raises(ValueError):
        validate_safe_ntfy_server_url("http://public-ntfy.example.com")


def test_action_url_prefers_seat_layout():
    url = choose_action_url(
        seat_layout_url="https://in.bookmyshow.com/movies/HYD/seat-layout/ET1/PRHN/99/20261225",
        showtime_url="https://in.bookmyshow.com/buytickets/a/movie-ET1-20261225",
        movie_url="https://in.bookmyshow.com/hyd/movies/a/ET1",
    )
    assert "seat-layout" in url
