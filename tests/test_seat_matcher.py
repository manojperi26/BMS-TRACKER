"""Tests for seat layout JSON parsing, row/range filtering, and consecutive matching."""

from backend.monitors.parsers import detect_waf_block, parse_bms_html_and_json, parse_bms_seat_layout_json
from backend.monitors.seat_matcher import SeatInfo, match_seats
from backend.monitors.simulator import build_bms_seat_layout_fixture


def test_consecutive_match_example_k17_k18():
    seats = [
        SeatInfo(row="K", number=n, label=f"K{n}", available=(n in (17, 18, 24)), grid_col=n)
        for n in range(1, 26)
    ]
    res = match_seats(
        seats=seats,
        preferred_row="K",
        seat_range_start=10,
        seat_range_end=25,
        min_consecutive_seats=2,
    )
    assert res.has_match is True
    assert res.matched_seats == ["K17", "K18"]
    assert res.consecutive_groups == [["K17", "K18"]]


def test_aisle_gap_prevents_false_consecutive_match():
    # K15 and K16 are physically separated by an aisle (grid_col jumps from 15 to 18)
    fixture = build_bms_seat_layout_fixture(
        available_labels={"K15", "K16"},
        row_label="K",
        start_num=10,
        end_num=20,
        aisle_after=15,
    )
    seats = parse_bms_seat_layout_json(fixture)
    res = match_seats(seats=seats, preferred_row="K", seat_range_start=10, seat_range_end=25, min_consecutive_seats=2)
    assert res.has_match is False
    assert res.filtered_available_seats == ["K15", "K16"]


def test_fixture_colareas_parsing_finds_adjacent_seats():
    fixture = build_bms_seat_layout_fixture(
        available_labels={"K17", "K18", "K19"},
        row_label="K",
        start_num=10,
        end_num=25,
        aisle_after=15,
    )
    parsed = parse_bms_html_and_json(html="<html></html>", captured_json_payloads=[fixture], url_type="seat_layout")
    assert parsed.has_verified_seat_layout is True
    res = match_seats(parsed.seats, preferred_row="K", seat_range_start=10, seat_range_end=25, min_consecutive_seats=2)
    assert res.has_match is True
    assert res.matched_seats == ["K17", "K18", "K19"]


def test_range_and_row_exclusion():
    seats = [
        SeatInfo(row="J", number=17, label="J17", available=True, grid_col=17),
        SeatInfo(row="J", number=18, label="J18", available=True, grid_col=18),
        SeatInfo(row="K", number=5, label="K5", available=True, grid_col=5),
        SeatInfo(row="K", number=6, label="K6", available=True, grid_col=6),
    ]
    res = match_seats(seats, preferred_row="K", seat_range_start=10, seat_range_end=25, min_consecutive_seats=2)
    assert res.has_match is False


def test_waf_block_detection():
    blocked, reason = detect_waf_block(
        html="<html><title>Just a moment...</title></html>",
        status_code=403,
        headers={"Server": "cloudflare"},
    )
    assert blocked is True
    assert "Cloudflare" in reason or "403" in reason

    ok_blocked, _ = detect_waf_block(html="<html><title>Avengers | BookMyShow</title></html>", status_code=200)
    assert ok_blocked is False
