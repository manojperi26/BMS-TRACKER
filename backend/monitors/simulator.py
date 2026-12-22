"""Built-in BookMyShow response simulator for automated testing and verification.

All simulated outcomes are strictly flagged with `is_simulated=True` so they are
never confused with real live BookMyShow availability.
"""

from __future__ import annotations

from typing import Any

from backend.monitors.parsers import ParsedPageData, ParsedShowtime
from backend.monitors.seat_matcher import SeatInfo, seat_from_label


def build_bms_seat_layout_fixture(
    available_labels: set[str],
    row_label: str = "K",
    start_num: int = 1,
    end_num: int = 25,
    aisle_after: int = 15,
) -> dict[str, Any]:
    """Generate a realistic BookMyShow `seatLayout.colAreas.objArea` JSON fixture."""
    obj_seats = []
    grid_col = 1
    for num in range(start_num, end_num + 1):
        label = f"{row_label.upper()}{num}"
        status = "1" if label in available_labels else "2"
        obj_seats.append(
            {
                "dispSeatNumber": str(num),
                "GridSeatNum": grid_col,
                "SeatStatus": status,
                "price": "350",
            }
        )
        grid_col += 1
        if num == aisle_after:
            # Sparse jump representing a physical aisle between seats
            grid_col += 2

    return {
        "seatLayout": {
            "colAreas": {
                "objArea": [
                    {
                        "AreaCode": "PRIME",
                        "AreaDesc": "PRIME",
                        "AreaPrice": "350",
                        "objRow": [
                            {
                                "PhyRowId": row_label.upper(),
                                "objSeat": obj_seats,
                            }
                        ],
                    }
                ]
            }
        }
    }


def build_simulated_page_data(
    scenario: str,
    movie_name: str,
    theatre_name: str,
    screen_number: str,
    show_date: str,
    showtime: str,
    seat_layout_url: str = "",
    preferred_row: str = "K",
    available_seats: list[str] | None = None,
    showtimes_override: list[dict[str, Any]] | None = None,
) -> ParsedPageData:
    """Build deterministic simulated ParsedPageData for testing scenarios."""
    movie = movie_name or "Avengers"
    theatre = theatre_name or "AAA Cinemas"
    screen = screen_number or "7"
    date = show_date or "2026-12-25"
    stime = showtime or "07:30 PM"
    target_row = (preferred_row.split(",")[0].strip().upper() if preferred_row else "K") or "K"

    if scenario == "sold_out":
        seats = [
            SeatInfo(row=target_row, number=n, label=f"{target_row}{n}", available=False, grid_col=n)
            for n in range(1, 26)
        ]
        return ParsedPageData(
            movie_name=movie,
            theatre_name=theatre,
            screen_number=screen,
            show_date=date,
            showtimes=[
                ParsedShowtime(
                    theatre_name=theatre,
                    screen_number=screen,
                    show_date=date,
                    showtime=stime,
                    status="SOLD_OUT",
                    available_seats_count=0,
                    seat_layout_url=seat_layout_url,
                )
            ],
            seats=seats,
            has_verified_seat_layout=True,
            is_sold_out=True,
            is_waiting=False,
            parser_source="simulator:sold_out",
            notes="[SIMULATED] All seats marked sold out.",
        )

    if scenario in ("available_showtime", "reopened"):
        if showtimes_override:
            parsed_sts = [
                ParsedShowtime(
                    theatre_name=st.get("theatre_name", theatre),
                    screen_number=str(st.get("screen_number", screen)),
                    show_date=st.get("show_date", date),
                    showtime=st.get("showtime", stime),
                    status=st.get("status", "AVAILABLE"),
                    available_seats_count=st.get("available_seats_count"),
                    seat_layout_url=st.get("seat_layout_url", seat_layout_url),
                )
                for st in showtimes_override
            ]
        else:
            parsed_sts = [
                ParsedShowtime(
                    theatre_name=theatre,
                    screen_number=screen,
                    show_date=date,
                    showtime=stime,
                    status="AVAILABLE",
                    available_seats_count=len(available_seats) if available_seats else None,
                    seat_layout_url=seat_layout_url,
                )
            ]
        seats: list[SeatInfo] = []
        if available_seats:
            for lbl in available_seats:
                s = seat_from_label(lbl, available=True)
                if s:
                    seats.append(s)
        return ParsedPageData(
            movie_name=movie,
            theatre_name=theatre,
            screen_number=screen,
            show_date=date,
            showtimes=parsed_sts,
            seats=seats,
            has_verified_seat_layout=bool(seats),
            is_sold_out=False,
            is_waiting=False,
            parser_source=f"simulator:{scenario}",
            notes=f"[SIMULATED] Scenario '{scenario}' triggered.",
        )

    if scenario == "available_seats":
        labels = available_seats or [f"{target_row}17", f"{target_row}18"]
        avail_set = {lbl.strip().upper() for lbl in labels if lbl.strip()}
        seats = []
        for n in range(1, 26):
            lbl = f"{target_row}{n}"
            seats.append(
                SeatInfo(
                    row=target_row,
                    number=n,
                    label=lbl,
                    available=(lbl in avail_set),
                    grid_col=n,
                )
            )
        # Also include any custom rows passed in available_seats
        existing = {s.label for s in seats}
        for lbl in avail_set:
            if lbl not in existing:
                s = seat_from_label(lbl, available=True)
                if s:
                    seats.append(s)
        return ParsedPageData(
            movie_name=movie,
            theatre_name=theatre,
            screen_number=screen,
            show_date=date,
            showtimes=[
                ParsedShowtime(
                    theatre_name=theatre,
                    screen_number=screen,
                    show_date=date,
                    showtime=stime,
                    status="AVAILABLE",
                    available_seats_count=len(avail_set),
                    seat_layout_url=seat_layout_url,
                )
            ],
            seats=seats,
            has_verified_seat_layout=True,
            is_sold_out=False,
            is_waiting=False,
            parser_source="simulator:available_seats",
            notes=f"[SIMULATED] Available seats: {', '.join(sorted(avail_set))}",
        )

    raise ValueError(f"Unsupported simulation scenario: {scenario}")
