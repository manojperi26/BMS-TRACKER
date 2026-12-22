"""BookMyShow URL validator and metadata extractor.

Handles the four primary BookMyShow URL formats:
1. Movie page:
   https://in.bookmyshow.com/{city}/movies/{movie-slug}/{ET_CODE}
   https://in.bookmyshow.com/movies/{city}/{movie-slug}/{ET_CODE}
2. Cinema / Theatre showtimes page:
   https://in.bookmyshow.com/cinemas/{city}/{cinema-slug}/buytickets/{VENUE_CODE}/{YYYYMMDD}
3. Showtime / buytickets page:
   https://in.bookmyshow.com/buytickets/{movie-slug}-{city}/movie-{citycode}-{ET_CODE}-MT/{YYYYMMDD}
   https://in.bookmyshow.com/buytickets/{movie-slug}-{city}/movie-{ET_CODE}-{YYYYMMDD}
4. Seat-layout page:
   https://in.bookmyshow.com/movies/{CITY_CODE}/seat-layout/{ET_CODE}/{VENUE_CODE}/{SESSION_ID}/{YYYYMMDD}
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from backend.security import validate_safe_bms_url

_DATE_PATTERN = re.compile(r"^(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$")
_EVENT_CODE_PATTERN = re.compile(r"(ET\d{6,10})", re.IGNORECASE)

_SEAT_LAYOUT_RE = re.compile(
    r"^/movies/(?P<city>[^/]+)/seat-layout/(?P<event>ET\d+)/(?P<venue>[A-Za-z0-9_-]+)/(?P<session>[A-Za-z0-9_-]+)(?:/(?P<date>\d{8}))?/?$",
    re.IGNORECASE,
)

_CINEMA_BUYTICKETS_RE = re.compile(
    r"^/cinemas/(?P<city>[^/]+)/(?P<slug>[^/]+)/buytickets/(?P<venue>[A-Za-z0-9_-]+)(?:/(?P<date>\d{8}))?/?$",
    re.IGNORECASE,
)

_CINEMA_PAGE_RE = re.compile(
    r"^/(?:(?P<city>[^/]+)/)?cinemas/(?P<slug>[^/]+)(?:/(?P<venue>[A-Za-z0-9_-]+))?/?$",
    re.IGNORECASE,
)

_MOVIE_BUYTICKETS_RE = re.compile(
    r"^/buytickets/(?P<slug>[^/]+)/movie-(?:(?P<citycode>[a-z]{2,8})-)?(?P<event>ET\d+)(?:-MT)?(?:/(?P<date>\d{8}))?/?$",
    re.IGNORECASE,
)

_MOVIE_BUYTICKETS_LEGACY_RE = re.compile(
    r"^/buytickets/(?P<slug>[^/]+)/movie-(?P<event>ET\d+)-(?P<date>\d{8})/?$",
    re.IGNORECASE,
)

_MOVIE_PAGE_RE = re.compile(
    r"^/(?P<city>[^/]+)/movies/(?P<slug>[^/]+)/(?P<event>ET\d+)/?$",
    re.IGNORECASE,
)

_MOVIE_PAGE_ALT_RE = re.compile(
    r"^/movies/(?P<city>[^/]+)/(?P<slug>[^/]+)/(?P<event>ET\d+)/?$",
    re.IGNORECASE,
)


def _format_slug(slug: str) -> str:
    cleaned = re.sub(r"[-_]+", " ", (slug or "").strip()).strip()
    return cleaned.title() if cleaned else ""


def _format_date(yyyymmdd: str | None) -> str:
    if not yyyymmdd:
        return ""
    m = _DATE_PATTERN.match(yyyymmdd)
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


@dataclass
class ParsedBmsUrl:
    url: str
    url_type: str  # movie | theatre | showtime | seat_layout
    city: str = ""
    movie_name: str = ""
    theatre_name: str = ""
    event_code: str = ""
    venue_code: str = ""
    session_id: str = ""
    show_date: str = ""  # YYYY-MM-DD

    def to_dict(self) -> dict[str, str]:
        return {
            "url": self.url,
            "url_type": self.url_type,
            "city": self.city,
            "movie_name": self.movie_name,
            "theatre_name": self.theatre_name,
            "event_code": self.event_code,
            "venue_code": self.venue_code,
            "session_id": self.session_id,
            "show_date": self.show_date,
        }


def parse_bms_url(url: str) -> ParsedBmsUrl:
    """Validate and extract structured metadata from a BookMyShow URL."""
    safe_url = validate_safe_bms_url(url)
    path = urlparse(safe_url).path.rstrip("/") or "/"

    # 1. Seat layout URL
    m = _SEAT_LAYOUT_RE.match(path)
    if m:
        return ParsedBmsUrl(
            url=safe_url,
            url_type="seat_layout",
            city=m.group("city").upper(),
            event_code=m.group("event").upper(),
            venue_code=m.group("venue").upper(),
            session_id=m.group("session"),
            show_date=_format_date(m.group("date")),
        )

    # 2. Cinema / theatre buytickets URL
    m = _CINEMA_BUYTICKETS_RE.match(path)
    if m:
        return ParsedBmsUrl(
            url=safe_url,
            url_type="theatre",
            city=_format_slug(m.group("city")),
            theatre_name=_format_slug(m.group("slug")),
            venue_code=m.group("venue").upper(),
            show_date=_format_date(m.group("date")),
        )

    # 3. Movie buytickets (showtimes) URL
    m = _MOVIE_BUYTICKETS_RE.match(path)
    if m:
        slug = m.group("slug")
        citycode = (m.group("citycode") or "").upper()
        movie_guess = slug
        city_guess = citycode
        if "-" in slug and citycode:
            parts = slug.rsplit("-", 1)
            movie_guess = parts[0]
            city_guess = parts[1].upper() if len(parts[1]) <= 4 else _format_slug(parts[1])
        return ParsedBmsUrl(
            url=safe_url,
            url_type="showtime",
            city=city_guess,
            movie_name=_format_slug(movie_guess),
            event_code=m.group("event").upper(),
            show_date=_format_date(m.group("date")),
        )

    m = _MOVIE_BUYTICKETS_LEGACY_RE.match(path)
    if m:
        return ParsedBmsUrl(
            url=safe_url,
            url_type="showtime",
            movie_name=_format_slug(m.group("slug")),
            event_code=m.group("event").upper(),
            show_date=_format_date(m.group("date")),
        )

    # 4. Movie overview page URL
    for pattern in (_MOVIE_PAGE_RE, _MOVIE_PAGE_ALT_RE):
        m = pattern.match(path)
        if m:
            return ParsedBmsUrl(
                url=safe_url,
                url_type="movie",
                city=_format_slug(m.group("city")),
                movie_name=_format_slug(m.group("slug")),
                event_code=m.group("event").upper(),
            )

    # 5. Generic cinema page URL
    m = _CINEMA_PAGE_RE.match(path)
    if m:
        return ParsedBmsUrl(
            url=safe_url,
            url_type="theatre",
            city=_format_slug(m.group("city") or ""),
            theatre_name=_format_slug(m.group("slug")),
            venue_code=(m.group("venue") or "").upper(),
        )

    # Fallback: valid BMS URL with optional event code extraction
    lower_path = path.lower()
    if "seat-layout" in lower_path or "booktickets" in lower_path:
        url_type = "seat_layout"
    elif "buytickets" in lower_path or "showtime" in lower_path:
        url_type = "showtime"
    elif "cinema" in lower_path or "theatre" in lower_path:
        url_type = "theatre"
    else:
        url_type = "movie"

    event_match = _EVENT_CODE_PATTERN.search(path)
    date_match = re.search(r"/(20\d{6})(?:/|$)", path)
    return ParsedBmsUrl(
        url=safe_url,
        url_type=url_type,
        event_code=event_match.group(1).upper() if event_match else "",
        show_date=_format_date(date_match.group(1)) if date_match else "",
    )


def choose_action_url(
    seat_layout_url: str = "",
    showtime_url: str = "",
    theatre_url: str = "",
    movie_url: str = "",
    primary_url: str = "",
) -> str:
    """Return the most direct BookMyShow URL to open from alerts."""
    for candidate in (seat_layout_url, showtime_url, theatre_url, movie_url, primary_url):
        if candidate and candidate.strip():
            return candidate.strip()
    return ""
