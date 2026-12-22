"""Multi-strategy BookMyShow page and API payload parsers.

Extracts verified showtime and seat-layout data using:
1. WAF / Cloudflare / CAPTCHA block detection (fails explicitly — never guesses!)
2. BookMyShow `colAreas.objArea` sparse seat-matrix JSON parser
3. JSON-LD (`application/ld+json`) event/movie metadata parser
4. Embedded `__INITIAL_STATE__` / `__NEXT_DATA__` / captured API JSON parser
5. Rendered DOM HTML fallback via BeautifulSoup4
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from bs4 import BeautifulSoup

from backend.monitors.seat_matcher import SeatInfo, parse_seat_label

_WAF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "challenges.cloudflare.com",
    "cf-turnstile",
    "enable javascript and cookies to continue",
    "access denied | bookmyshow",
    "you have been blocked",
    "sorry, you have been blocked",
    "verify you are human",
    "g-recaptcha",
    "hcaptcha",
)

_SHOWTIME_TEXT_RE = re.compile(r"\b(0?[1-9]|1[0-2]):([0-5]\d)\s*(AM|PM)\b", re.IGNORECASE)
_INITIAL_STATE_RE = re.compile(
    r"(?:window\.__INITIAL_STATE__|__INITIAL_STATE__)\s*=\s*(\{.+?\})\s*;?\s*(?:</script>|\n)",
    re.DOTALL,
)


@dataclass
class ParsedShowtime:
    """Single screening/showtime extracted from a page or JSON payload."""

    theatre_name: str = ""
    screen_number: str = ""
    show_date: str = ""
    showtime: str = ""
    status: str = "AVAILABLE"  # AVAILABLE | SOLD_OUT | WAITING
    available_seats_count: int | None = None
    seat_layout_url: str = ""


@dataclass
class ParsedPageData:
    """Structured result parsed from live HTML/JSON or a simulation payload."""

    movie_name: str = ""
    theatre_name: str = ""
    screen_number: str = ""
    show_date: str = ""
    showtimes: list[ParsedShowtime] = field(default_factory=list)
    seats: list[SeatInfo] = field(default_factory=list)
    has_verified_seat_layout: bool = False
    is_sold_out: bool = False
    is_waiting: bool = False
    parser_source: str = ""
    notes: str = ""


def detect_waf_block(html: str, status_code: int | None = None, headers: dict[str, str] | None = None) -> tuple[bool, str]:
    """Detect Cloudflare/WAF/CAPTCHA challenge responses honestly."""
    hdrs = {k.lower(): str(v).lower() for k, v in (headers or {}).items()}
    server = hdrs.get("server", "")
    cf_mitigated = hdrs.get("cf-mitigated", "")

    if cf_mitigated == "challenge":
        return True, f"Cloudflare challenge header detected (HTTP {status_code or 'unknown'})."

    lower = (html or "")[:20000].lower()
    if status_code in (403, 429, 503):
        if "cloudflare" in server or any(m in lower for m in _WAF_MARKERS):
            code_label = "rate-limited (429)" if status_code == 429 else f"blocked (HTTP {status_code})"
            return True, f"BookMyShow/Cloudflare {code_label} automated access."
        if status_code == 403:
            return True, "HTTP 403 Forbidden returned by BookMyShow (likely WAF/bot protection)."
        if status_code == 429:
            return True, "HTTP 429 Too Many Requests — increase your monitoring interval."

    for marker in _WAF_MARKERS:
        if marker in lower:
            return True, f"Anti-bot/CAPTCHA challenge page detected ('{marker}')."

    return False, ""


def _parse_bms_seat_status(raw_status: Any) -> bool:
    """Interpret BookMyShow seat availability codes safely.

    In BMS `objSeat`, `SeatStatus` is commonly:
    - '1' / 1 / 'A' / 'AVAILABLE' -> available
    - '2' / 2 / 'B' / '0' / 'SOLD' / 'BOOKED' / 'BLOCKED' -> unavailable
    """
    if isinstance(raw_status, bool):
        return raw_status
    val = str(raw_status or "").strip().upper()
    if val in ("1", "A", "AVAILABLE", "OPEN", "FREE"):
        return True
    return False


def parse_bms_seat_layout_json(payload: Any) -> list[SeatInfo]:
    """Parse BookMyShow `seatLayout.colAreas.objArea` JSON structure into SeatInfo list."""
    if not isinstance(payload, dict):
        return []

    # Support nested variants
    seat_layout = payload.get("seatLayout") or payload.get("SeatLayout") or payload
    col_areas = seat_layout.get("colAreas") if isinstance(seat_layout, dict) else None
    areas: list[Any] = []
    if isinstance(col_areas, dict):
        areas = col_areas.get("objArea") or []
    elif isinstance(seat_layout, dict) and "objArea" in seat_layout:
        areas = seat_layout.get("objArea") or []
    elif isinstance(payload, dict) and "areas" in payload:
        areas = payload.get("areas") or []

    seats: list[SeatInfo] = []
    for area in areas:
        if not isinstance(area, dict):
            continue
        category = str(area.get("AreaDesc") or area.get("AreaCode") or area.get("name") or "")
        rows = area.get("objRow") or area.get("rows") or []
        for row in rows:
            if not isinstance(row, dict):
                continue
            phy_row = str(row.get("PhyRowId") or row.get("rowLabel") or row.get("row") or "").strip().upper()
            row_seats = row.get("objSeat") or row.get("seats") or []
            for s in row_seats:
                if not isinstance(s, dict):
                    continue
                disp_num_raw = s.get("dispSeatNumber") or s.get("SeatNumber") or s.get("seatNumber") or s.get("number")
                grid_col_raw = s.get("GridSeatNum") or s.get("gridCol") or s.get("col")
                status_raw = s.get("SeatStatus") if "SeatStatus" in s else s.get("status", s.get("available"))

                # Ignore explicit spacer / non-seat items
                seat_status_str = str(status_raw or "").strip()
                if disp_num_raw in (None, "", "0") and seat_status_str == "0":
                    continue

                row_label = phy_row
                seat_num: int | None = None
                if disp_num_raw is not None:
                    parsed = parse_seat_label(f"{phy_row}{disp_num_raw}") if phy_row else parse_seat_label(str(disp_num_raw))
                    if parsed:
                        row_label, seat_num = parsed
                    else:
                        try:
                            seat_num = int(str(disp_num_raw).strip())
                        except ValueError:
                            seat_num = None

                if not row_label or seat_num is None:
                    continue

                grid_col: int | None = None
                if grid_col_raw is not None:
                    try:
                        grid_col = int(str(grid_col_raw).strip())
                    except ValueError:
                        grid_col = None

                available = _parse_bms_seat_status(status_raw)
                seats.append(
                    SeatInfo(
                        row=row_label,
                        number=seat_num,
                        label=f"{row_label}{seat_num}",
                        available=available,
                        grid_col=grid_col,
                        category=category,
                        price=str(s.get("price") or area.get("AreaPrice") or ""),
                    )
                )
    return seats


def _extract_json_ld(soup: BeautifulSoup) -> dict[str, Any]:
    """Extract Movie / Event / Screening metadata from JSON-LD scripts."""
    result: dict[str, Any] = {"movie_name": "", "theatre_name": "", "showtimes": []}
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text(strip=True)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("@type") or "").lower()
            if item_type in ("movie", "event", "screeningevent") and not result["movie_name"]:
                result["movie_name"] = str(item.get("name") or "").strip()
            location = item.get("location")
            if isinstance(location, dict) and not result["theatre_name"]:
                result["theatre_name"] = str(location.get("name") or "").strip()
            work = item.get("workPresented")
            if isinstance(work, dict) and not result["movie_name"]:
                result["movie_name"] = str(work.get("name") or "").strip()
            start_date = item.get("startDate")
            if start_date and item_type == "screeningevent":
                result["showtimes"].append(
                    ParsedShowtime(
                        theatre_name=result["theatre_name"],
                        show_date=str(start_date)[:10],
                        showtime=str(start_date)[11:16] if len(str(start_date)) >= 16 else "",
                        status="AVAILABLE",
                    )
                )
    return result


def _parse_seats_from_dom(soup: BeautifulSoup) -> list[SeatInfo]:
    """Fallback DOM parser for rendered seat-layout pages (only verified labelled seats)."""
    seats: list[SeatInfo] = []
    seen: set[str] = set()

    # Check common semantic attributes used in rendered seat grids
    candidates = soup.select("[data-seat-id], [data-seat], a._available, a._blocked, button[aria-label]")
    for el in candidates:
        seat_attr = (
            el.get("data-seat-id")
            or el.get("data-seat")
            or el.get("aria-label")
            or el.get("title")
            or ""
        )
        # Extract e.g. "K17" from "Seat K17 available"
        label_match = re.search(r"\b([A-Za-z]{1,2}\d{1,3})\b", str(seat_attr))
        if not label_match:
            continue
        parsed = parse_seat_label(label_match.group(1))
        if not parsed:
            continue
        row, num = parsed
        label = f"{row}{num}"
        if label in seen:
            continue

        classes = " ".join(el.get("class") or []).lower()
        aria = str(el.get("aria-label") or "").lower()
        disabled = el.has_attr("disabled") or el.get("aria-disabled") == "true"

        if "available" in classes or "available" in aria or el.get("data-status", "").lower() == "available":
            available = True
        elif any(k in classes or k in aria for k in ("blocked", "sold", "booked", "reserved")) or disabled:
            available = False
        else:
            # Do not guess seat availability if status cannot be verified
            continue

        seen.add(label)
        seats.append(SeatInfo(row=row, number=num, label=label, available=available))
    return seats


def _parse_showtimes_from_dom(soup: BeautifulSoup, default_theatre: str = "") -> list[ParsedShowtime]:
    """Extract visible showtime slots from rendered showtime listing HTML."""
    showtimes: list[ParsedShowtime] = []
    seen: set[tuple[str, str]] = set()

    # BookMyShow historically tags showtime links with data-date-time / data-venue-code / showtime pills
    for el in soup.select("[data-date-time], a.showtime-pill, button[data-showtime], a[href*='seat-layout']"):
        text = el.get_text(" ", strip=True)
        dt_attr = str(el.get("data-date-time") or el.get("data-showtime") or text)
        m = _SHOWTIME_TEXT_RE.search(dt_attr)
        if not m:
            continue
        showtime_str = f"{int(m.group(1)):02d}:{m.group(2)} {m.group(3).upper()}"
        theatre = str(el.get("data-venue-name") or default_theatre or "").strip()
        href = str(el.get("href") or "")
        if href.startswith("/"):
            href = f"https://in.bookmyshow.com{href}"

        classes = " ".join(el.get("class") or []).lower()
        avail_attr = str(el.get("data-availability") or "").lower()
        sold_out = (
            "sold" in classes
            or "sold" in avail_attr
            or "sold out" in text.lower()
            or "not available" in classes
            or el.get("data-status") == "0"
        )
        key = (theatre.lower(), showtime_str)
        if key in seen:
            continue
        seen.add(key)
        showtimes.append(
            ParsedShowtime(
                theatre_name=theatre,
                showtime=showtime_str,
                status="SOLD_OUT" if sold_out else "AVAILABLE",
                seat_layout_url=href if "seat-layout" in href else "",
            )
        )
    return showtimes


def parse_bms_html_and_json(
    html: str,
    captured_json_payloads: list[Any] | None = None,
    url_type: str = "movie",
) -> ParsedPageData:
    """Parse HTML plus any captured network JSON payloads into verified ParsedPageData."""
    result = ParsedPageData()
    sources: list[str] = []

    # 1. Inspect captured JSON API payloads (most accurate when available via Playwright)
    for payload in captured_json_payloads or []:
        seats = parse_bms_seat_layout_json(payload)
        if seats:
            result.seats = seats
            result.has_verified_seat_layout = True
            sources.append("network-json-seat-layout")
            break

    soup = BeautifulSoup(html or "", "lxml") if html else BeautifulSoup("", "lxml")

    # 2. Extract page title fallback for movie name
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
        if "bookmyshow" in title.lower():
            clean = re.split(r"\s*[|\-–]\s*", title)[0].strip()
            if clean and not result.movie_name:
                result.movie_name = clean

    # 3. JSON-LD extraction
    ld = _extract_json_ld(soup)
    if ld["movie_name"] and not result.movie_name:
        result.movie_name = ld["movie_name"]
    if ld["theatre_name"] and not result.theatre_name:
        result.theatre_name = ld["theatre_name"]
    if ld["showtimes"]:
        result.showtimes.extend(ld["showtimes"])
        sources.append("json-ld")

    # 4. Inline __INITIAL_STATE__ seat layout check
    if not result.has_verified_seat_layout and html:
        m = _INITIAL_STATE_RE.search(html)
        if m:
            try:
                state_obj = json.loads(m.group(1))
                seats = parse_bms_seat_layout_json(state_obj)
                if seats:
                    result.seats = seats
                    result.has_verified_seat_layout = True
                    sources.append("initial-state-json")
            except json.JSONDecodeError:
                pass

    # 5. DOM fallback for showtimes and seats
    if not result.showtimes:
        dom_showtimes = _parse_showtimes_from_dom(soup, default_theatre=result.theatre_name)
        if dom_showtimes:
            result.showtimes = dom_showtimes
            sources.append("dom-showtimes")

    if not result.has_verified_seat_layout and url_type == "seat_layout":
        dom_seats = _parse_seats_from_dom(soup)
        if dom_seats:
            result.seats = dom_seats
            result.has_verified_seat_layout = True
            sources.append("dom-seats")

    # 6. Derive high-level availability flags ONLY from verified evidence
    page_text = soup.get_text(" ", strip=True).lower()[:15000]
    if result.has_verified_seat_layout:
        any_open = any(s.available for s in result.seats)
        result.is_sold_out = not any_open and len(result.seats) > 0
        result.is_waiting = False
    elif result.showtimes:
        any_open = any(st.status == "AVAILABLE" for st in result.showtimes)
        result.is_sold_out = not any_open
        result.is_waiting = False
    else:
        if "sold out" in page_text or "housefull" in page_text:
            result.is_sold_out = True
            sources.append("text-sold-out")
        else:
            result.is_waiting = True
            result.notes = (
                "No verified showtime or seat-layout data was exposed in the fetched response. "
                "BookMyShow renders dynamic content client-side; enable Playwright or confirm the URL."
            )

    result.parser_source = "+".join(sources) if sources else "none"
    return result
