"""Seat filtering and consecutive-seat run matching logic.

Handles both sequential seat numbering (e.g., K17, K18) and BookMyShow's
sparse grid numbering (`grid_col` from `GridSeatNum`) so aisles/stairs never
cause false consecutive matches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

_SEAT_LABEL_RE = re.compile(r"^([A-Za-z]+)\s*-?\s*(\d+)$")


@dataclass(frozen=True)
class SeatInfo:
    """Verified single seat extracted from a seat-layout source."""

    row: str
    number: int
    label: str
    available: bool
    grid_col: int | None = None
    category: str = ""
    price: str = ""


@dataclass
class SeatMatchResult:
    """Outcome of matching seats against user watch criteria."""

    total_seats_inspected: int = 0
    total_available_seats: int = 0
    filtered_available_seats: list[str] = field(default_factory=list)
    consecutive_groups: list[list[str]] = field(default_factory=list)
    matched_seats: list[str] = field(default_factory=list)
    has_match: bool = False
    summary: str = ""


def parse_seat_label(label: str) -> tuple[str, int] | None:
    """Parse a seat identifier like 'K17' or 'AA-4' into ('K', 17)."""
    cleaned = (label or "").strip().upper()
    m = _SEAT_LABEL_RE.match(cleaned)
    if not m:
        return None
    return m.group(1), int(m.group(2))


def seat_from_label(label: str, available: bool = True, grid_col: int | None = None) -> SeatInfo | None:
    parsed = parse_seat_label(label)
    if not parsed:
        return None
    row, num = parsed
    return SeatInfo(
        row=row,
        number=num,
        label=f"{row}{num}",
        available=available,
        grid_col=grid_col,
    )


def _normalize_row_filter(preferred_row: str) -> set[str]:
    if not preferred_row:
        return set()
    return {r.strip().upper() for r in preferred_row.split(",") if r.strip()}


def _is_adjacent(prev: SeatInfo, curr: SeatInfo) -> bool:
    """Determine if two seats in the same row are physically adjacent."""
    # If both carry real grid column indices (from BMS GridSeatNum), trust them.
    if prev.grid_col is not None and curr.grid_col is not None:
        return (curr.grid_col - prev.grid_col) == 1
    # Otherwise rely on consecutive numeric seat numbers.
    return (curr.number - prev.number) == 1


def match_seats(
    seats: Iterable[SeatInfo],
    preferred_row: str = "",
    seat_range_start: int | None = None,
    seat_range_end: int | None = None,
    min_consecutive_seats: int = 1,
) -> SeatMatchResult:
    """Evaluate verified seats against row, range, and consecutive-seat rules."""
    all_seats = list(seats)
    min_consec = max(1, int(min_consecutive_seats or 1))
    allowed_rows = _normalize_row_filter(preferred_row)

    total_available = [s for s in all_seats if s.available]

    # Filter available seats by preferred row(s) and seat number range
    by_row: dict[str, list[SeatInfo]] = {}
    filtered_labels: list[str] = []

    for seat in total_available:
        row_key = seat.row.upper()
        if allowed_rows and row_key not in allowed_rows:
            continue
        if seat_range_start is not None and seat.number < seat_range_start:
            continue
        if seat_range_end is not None and seat.number > seat_range_end:
            continue
        by_row.setdefault(row_key, []).append(seat)
        filtered_labels.append(seat.label)

    # Deduplicate seats per row by (number, grid_col) and sort left-to-right
    consecutive_groups: list[list[str]] = []
    matched_set: set[str] = set()
    ordered_matched: list[str] = []

    for row_key in sorted(by_row.keys()):
        row_seats = by_row[row_key]
        # Sort by grid_col if available for all seats in the row, else by number
        all_have_grid = all(s.grid_col is not None for s in row_seats)
        dedup: dict[int, SeatInfo] = {}
        for s in row_seats:
            key = s.grid_col if all_have_grid and s.grid_col is not None else s.number
            dedup[key] = s
        sorted_seats = [dedup[k] for k in sorted(dedup.keys())]

        if not sorted_seats:
            continue

        # Build contiguous runs respecting physical gaps/aisles
        current_run: list[SeatInfo] = [sorted_seats[0]]
        for prev, curr in zip(sorted_seats, sorted_seats[1:]):
            if _is_adjacent(prev, curr):
                current_run.append(curr)
            else:
                if len(current_run) >= min_consec:
                    labels = [s.label for s in current_run]
                    consecutive_groups.append(labels)
                    for lbl in labels:
                        if lbl not in matched_set:
                            matched_set.add(lbl)
                            ordered_matched.append(lbl)
                current_run = [curr]

        if len(current_run) >= min_consec:
            labels = [s.label for s in current_run]
            consecutive_groups.append(labels)
            for lbl in labels:
                if lbl not in matched_set:
                    matched_set.add(lbl)
                    ordered_matched.append(lbl)

    has_match = bool(ordered_matched)

    if has_match:
        groups_str = ", ".join(["-".join([g[0], g[-1]]) if len(g) > 2 else ",".join(g) for g in consecutive_groups])
        summary = (
            f"Matched {len(ordered_matched)} seat(s) in {len(consecutive_groups)} consecutive "
            f"group(s) [{groups_str}] (min {min_consec})"
        )
    elif filtered_labels:
        summary = (
            f"{len(filtered_labels)} seat(s) open in target range, but no {min_consec} consecutive seats."
        )
    elif total_available:
        summary = f"{len(total_available)} seat(s) available overall, none matching selected row/range filter."
    else:
        summary = "No available seats found in verified seat layout."

    return SeatMatchResult(
        total_seats_inspected=len(all_seats),
        total_available_seats=len(total_available),
        filtered_available_seats=sorted(set(filtered_labels), key=lambda x: (parse_seat_label(x) or ("", 0))),
        consecutive_groups=consecutive_groups,
        matched_seats=ordered_matched,
        has_match=has_match,
        summary=summary,
    )
