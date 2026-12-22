"""BookMyShow city-wide theatre discovery parser & respectful fetcher.

Important honesty guarantees:
- Extracts ONLY real theatres actually present in fetched HTML or JSON payloads.
- NEVER invents or guesses theatre names when BookMyShow blocks access.
- Clearly marks theatres lacking a valid BookMyShow URL / venue code as unsupported.
- Uses an explicit `is_simulated=True` fixture ONLY when explicitly requested in
  test/simulator mode (never silently mixed with live discovery).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from backend.monitors.cities import BmsCity
from backend.monitors.fetcher import FetchResult, fetch_bms_page
from backend.security import validate_safe_bms_url

_CINEMA_LINK_RE = re.compile(
    r"/cinemas/(?:(?P<city>[^/]+)/)?(?P<slug>[^/]+)(?:/buytickets)?/(?P<venue>[A-Za-z0-9_-]+)(?:/\d{8})?/?$",
    re.IGNORECASE,
)

_INITIAL_STATE_RE = re.compile(
    r"(?:window\.__INITIAL_STATE__|__INITIAL_STATE__)\s*=\s*(\{.+?\})\s*;?\s*(?:</script>|\n)",
    re.DOTALL,
)


@dataclass
class DiscoveredTheatreData:
    venue_code: str
    theatre_name: str
    location: str = ""
    cinema_url: str = ""
    is_supported: bool = True
    support_note: str = ""
    source: str = ""
    is_simulated: bool = False


@dataclass
class TheatreDiscoveryResult:
    ok: bool
    city_slug: str
    theatres: list[DiscoveredTheatreData] = field(default_factory=list)
    fetch_method: str = ""
    http_status: int | None = None
    error_code: str = ""
    error_message: str = ""
    is_simulated: bool = False


def normalize_theatre_key(venue_code: str, theatre_name: str) -> str:
    """Stable deduplication key for a theatre within a city."""
    code = (venue_code or "").strip().upper()
    if code:
        return f"code:{code}"
    clean_name = re.sub(r"[^a-z0-9]+", " ", (theatre_name or "").strip().lower()).strip()
    return f"name:{clean_name}"


def _build_safe_cinema_url(raw_url: str, base: str = "https://in.bookmyshow.com") -> str:
    if not raw_url:
        return ""
    candidate = raw_url.strip()
    if candidate.startswith("/"):
        candidate = urljoin(base, candidate)
    try:
        return validate_safe_bms_url(candidate)
    except ValueError:
        return ""


def _extract_venues_from_json_obj(obj: Any, found: list[DiscoveredTheatreData], city_slug: str) -> None:
    """Recursively scan captured JSON objects for authentic venue/cinema records."""
    if isinstance(obj, list):
        for item in obj:
            _extract_venues_from_json_obj(item, found, city_slug)
        return
    if not isinstance(obj, dict):
        return

    name = (
        obj.get("VenueName")
        or obj.get("venueName")
        or obj.get("cinemaName")
        or (obj.get("name") if str(obj.get("@type") or "").lower() == "movietheater" else None)
    )
    code = obj.get("VenueCode") or obj.get("venueCode") or obj.get("cinemaCode") or ""

    if name and (code or obj.get("VenueAddress") or obj.get("venueUrl") or obj.get("url")):
        theatre_name = str(name).strip()
        venue_code = str(code).strip().upper()
        location = str(
            obj.get("VenueAddress")
            or obj.get("venueAddress")
            or obj.get("SubRegionName")
            or obj.get("area")
            or ""
        ).strip()
        raw_url = str(obj.get("venueUrl") or obj.get("buyticketsUrl") or obj.get("url") or "").strip()
        if not raw_url and venue_code:
            slug = re.sub(r"[^a-z0-9]+", "-", theatre_name.lower()).strip("-")
            raw_url = f"https://in.bookmyshow.com/cinemas/{city_slug}/{slug}/buytickets/{venue_code}"
        cinema_url = _build_safe_cinema_url(raw_url)
        is_closed = str(obj.get("VenueStatus") or obj.get("status") or "").strip().lower() in (
            "closed",
            "inactive",
            "unavailable",
        )
        supported = bool(cinema_url and venue_code and not is_closed)
        note = ""
        if is_closed:
            note = "Marked closed/unavailable by BookMyShow."
        elif not venue_code:
            note = "Missing BookMyShow venue code; direct monitoring unsupported."
        elif not cinema_url:
            note = "No valid BookMyShow URL available."

        found.append(
            DiscoveredTheatreData(
                venue_code=venue_code,
                theatre_name=theatre_name,
                location=location,
                cinema_url=cinema_url,
                is_supported=supported,
                support_note=note,
                source="live-bms-json",
            )
        )
        return

    for v in obj.values():
        if isinstance(v, (dict, list)):
            _extract_venues_from_json_obj(v, found, city_slug)


def _extract_json_ld_theatres(soup: BeautifulSoup, city_slug: str) -> list[DiscoveredTheatreData]:
    out: list[DiscoveredTheatreData] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text(strip=True)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        _extract_venues_from_json_obj(data, out, city_slug)
    return out


def _extract_dom_theatres(soup: BeautifulSoup, city_slug: str) -> list[DiscoveredTheatreData]:
    out: list[DiscoveredTheatreData] = []
    for a in soup.select("a[href*='/cinemas/']"):
        href = str(a.get("href") or "").strip()
        full_url = _build_safe_cinema_url(href)
        if not full_url:
            continue
        m = _CINEMA_LINK_RE.search(href)
        if not m:
            continue
        venue_code = (m.group("venue") or "").upper()
        name = a.get_text(" ", strip=True)
        if not name or len(name) < 2:
            name = re.sub(r"[-_]+", " ", m.group("slug")).strip().title()
        location = str(a.get("data-subregion") or a.get("data-location") or "").strip()
        if not location:
            parent = a.parent
            if parent:
                loc_el = parent.select_one(".location, .address, [data-subregion]")
                if loc_el and loc_el is not a:
                    location = loc_el.get_text(" ", strip=True)
        out.append(
            DiscoveredTheatreData(
                venue_code=venue_code,
                theatre_name=name[:255],
                location=location[:255],
                cinema_url=full_url,
                is_supported=bool(venue_code and full_url),
                support_note="" if venue_code else "Missing venue code in listing link.",
                source="live-bms-html",
            )
        )
    return out


def parse_bms_cinemas_html_and_json(
    html: str,
    city_slug: str,
    captured_json_payloads: list[Any] | None = None,
) -> list[DiscoveredTheatreData]:
    """Extract and deduplicate authentic theatre listings from HTML and/or JSON payloads."""
    raw_items: list[DiscoveredTheatreData] = []

    for payload in captured_json_payloads or []:
        _extract_venues_from_json_obj(payload, raw_items, city_slug)

    soup = BeautifulSoup(html or "", "lxml") if html else BeautifulSoup("", "lxml")

    if not raw_items:
        raw_items.extend(_extract_json_ld_theatres(soup, city_slug))

    if not raw_items and html:
        m = _INITIAL_STATE_RE.search(html)
        if m:
            try:
                state_obj = json.loads(m.group(1))
                _extract_venues_from_json_obj(state_obj, raw_items, city_slug)
            except json.JSONDecodeError:
                pass

    if not raw_items:
        raw_items.extend(_extract_dom_theatres(soup, city_slug))

    # Deduplicate by normalized venue_code / name while preferring richer entries
    deduped: dict[str, DiscoveredTheatreData] = {}
    for item in raw_items:
        if not item.theatre_name:
            continue
        key = normalize_theatre_key(item.venue_code, item.theatre_name)
        existing = deduped.get(key)
        if not existing:
            deduped[key] = item
        else:
            if not existing.location and item.location:
                existing.location = item.location
            if not existing.cinema_url and item.cinema_url:
                existing.cinema_url = item.cinema_url
                existing.is_supported = item.is_supported
                existing.support_note = item.support_note

    return sorted(deduped.values(), key=lambda t: t.theatre_name.lower())


async def discover_theatres_live(
    city: BmsCity,
    fetch_mode: str = "auto",
    playwright_enabled: bool = True,
    playwright_headless: bool = True,
    timeout_seconds: int = 20,
) -> TheatreDiscoveryResult:
    """Attempt respectful live discovery of theatres in `city` from BookMyShow."""
    last_res: FetchResult | None = None

    for url in (city.cinemas_url, city.explore_cinemas_url):
        res = await fetch_bms_page(
            url=url,
            fetch_mode=fetch_mode,
            url_type="theatre",
            playwright_enabled=playwright_enabled,
            playwright_headless=playwright_headless,
            timeout_seconds=timeout_seconds,
        )
        last_res = res
        if not res.ok:
            # Respect WAF / rate-limit blocks immediately without trying backup URLs
            if res.error_code in ("WAF_BLOCKED", "RATE_LIMITED"):
                return TheatreDiscoveryResult(
                    ok=False,
                    city_slug=city.slug,
                    fetch_method=res.method,
                    http_status=res.http_status,
                    error_code=res.error_code,
                    error_message=(
                        f"{res.error_message} No theatre names were invented. "
                        "You can add real BookMyShow cinema URLs manually below."
                    ),
                )
            continue

        theatres = parse_bms_cinemas_html_and_json(
            html=res.html,
            city_slug=city.slug,
            captured_json_payloads=res.captured_json,
        )
        if theatres:
            return TheatreDiscoveryResult(
                ok=True,
                city_slug=city.slug,
                theatres=theatres,
                fetch_method=res.method,
                http_status=res.http_status,
            )

    if last_res and not last_res.ok:
        return TheatreDiscoveryResult(
            ok=False,
            city_slug=city.slug,
            fetch_method=last_res.method,
            http_status=last_res.http_status,
            error_code=last_res.error_code,
            error_message=(
                f"{last_res.error_message} No theatre names were invented. "
                "You can add real BookMyShow cinema URLs manually below."
            ),
        )

    return TheatreDiscoveryResult(
        ok=False,
        city_slug=city.slug,
        fetch_method=last_res.method if last_res else fetch_mode,
        http_status=last_res.http_status if last_res else None,
        error_code="NO_THEATRES_EXPOSED",
        error_message=(
            "BookMyShow responded without exposing structured cinema listings. "
            "Enable Playwright or add real BookMyShow cinema URLs manually."
        ),
    )


def build_simulated_city_theatres(city: BmsCity, include_extra: bool = False) -> TheatreDiscoveryResult:
    """Explicit test-only theatre fixture (ALWAYS tagged is_simulated=True)."""
    code = city.code[:3].upper()
    items = [
        DiscoveredTheatreData(
            venue_code=f"{code}A",
            theatre_name=f"[TEST] Sample Multiplex A ({city.name})",
            location="Central District (Simulated)",
            cinema_url=f"https://in.bookmyshow.com/cinemas/{city.slug}/sample-multiplex-a/buytickets/{code}A",
            is_supported=True,
            source="simulator",
            is_simulated=True,
        ),
        DiscoveredTheatreData(
            venue_code=f"{code}B",
            theatre_name=f"[TEST] Sample Cinema B ({city.name})",
            location="West End Mall (Simulated)",
            cinema_url=f"https://in.bookmyshow.com/cinemas/{city.slug}/sample-cinema-b/buytickets/{code}B",
            is_supported=True,
            source="simulator",
            is_simulated=True,
        ),
        DiscoveredTheatreData(
            venue_code="",
            theatre_name=f"[TEST] Unsupported Heritage Hall ({city.name})",
            location="Old Town (Simulated)",
            cinema_url="",
            is_supported=False,
            support_note="No BookMyShow online booking URL / venue code available.",
            source="simulator",
            is_simulated=True,
        ),
    ]
    if include_extra:
        items.append(
            DiscoveredTheatreData(
                venue_code=f"{code}C",
                theatre_name=f"[TEST] Newly Opened IMAX C ({city.name})",
                location="Tech Corridor (Simulated)",
                cinema_url=f"https://in.bookmyshow.com/cinemas/{city.slug}/newly-opened-imax-c/buytickets/{code}C",
                is_supported=True,
                source="simulator",
                is_simulated=True,
            )
        )
    return TheatreDiscoveryResult(
        ok=True,
        city_slug=city.slug,
        theatres=items,
        fetch_method="simulator",
        http_status=200,
        is_simulated=True,
    )
