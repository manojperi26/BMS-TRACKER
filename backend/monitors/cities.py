"""Real BookMyShow India city directory for searchable city selection."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BmsCity:
    slug: str
    code: str
    name: str
    state: str

    @property
    def cinemas_url(self) -> str:
        return f"https://in.bookmyshow.com/{self.slug}/cinemas"

    @property
    def explore_cinemas_url(self) -> str:
        return f"https://in.bookmyshow.com/explore/cinemas-{self.slug}"

    def to_dict(self) -> dict[str, str]:
        return {
            "slug": self.slug,
            "code": self.code,
            "name": self.name,
            "state": self.state,
            "cinemas_url": self.cinemas_url,
            "explore_cinemas_url": self.explore_cinemas_url,
        }


BMS_CITIES: tuple[BmsCity, ...] = (
    BmsCity("hyderabad", "HYD", "Hyderabad", "Telangana"),
    BmsCity("mumbai", "MUMBAI", "Mumbai", "Maharashtra"),
    BmsCity("bengaluru", "BANG", "Bengaluru", "Karnataka"),
    BmsCity("chennai", "CHEN", "Chennai", "Tamil Nadu"),
    BmsCity("national-capital-region-ncr", "NCR", "Delhi-NCR", "Delhi NCR"),
    BmsCity("pune", "PUNE", "Pune", "Maharashtra"),
    BmsCity("kolkata", "KOLK", "Kolkata", "West Bengal"),
    BmsCity("ahmedabad", "AHD", "Ahmedabad", "Gujarat"),
    BmsCity("kochi", "KOCH", "Kochi", "Kerala"),
    BmsCity("jaipur", "JAIP", "Jaipur", "Rajasthan"),
    BmsCity("chandigarh", "CHD", "Chandigarh", "Chandigarh"),
    BmsCity("lucknow", "LUCK", "Lucknow", "Uttar Pradesh"),
    BmsCity("indore", "IND", "Indore", "Madhya Pradesh"),
    BmsCity("bhopal", "BHOP", "Bhopal", "Madhya Pradesh"),
    BmsCity("coimbatore", "COIM", "Coimbatore", "Tamil Nadu"),
    BmsCity("visakhapatnam", "VIZAG", "Visakhapatnam", "Andhra Pradesh"),
    BmsCity("vijayawada", "VIJ", "Vijayawada", "Andhra Pradesh"),
    BmsCity("nagpur", "NAGP", "Nagpur", "Maharashtra"),
    BmsCity("surat", "SURAT", "Surat", "Gujarat"),
    BmsCity("vadodara", "VAD", "Vadodara", "Gujarat"),
    BmsCity("patna", "PATN", "Patna", "Bihar"),
    BmsCity("bhubaneswar", "BBSR", "Bhubaneswar", "Odisha"),
    BmsCity("guwahati", "GUW", "Guwahati", "Assam"),
    BmsCity("thiruvananthapuram", "TRIV", "Thiruvananthapuram", "Kerala"),
    BmsCity("madurai", "MADU", "Madurai", "Tamil Nadu"),
    BmsCity("mysuru", "MYS", "Mysuru", "Karnataka"),
    BmsCity("mangaluru", "MLR", "Mangaluru", "Karnataka"),
    BmsCity("warangal", "WAR", "Warangal", "Telangana"),
    BmsCity("tirupati", "TIR", "Tirupati", "Andhra Pradesh"),
    BmsCity("noida", "NOIDA", "Noida", "Uttar Pradesh"),
    BmsCity("gurugram", "GURG", "Gurugram", "Haryana"),
    BmsCity("nashik", "NASH", "Nashik", "Maharashtra"),
    BmsCity("raipur", "RAIP", "Raipur", "Chhattisgarh"),
    BmsCity("ranchi", "RANC", "Ranchi", "Jharkhand"),
    BmsCity("dehradun", "DEH", "Dehradun", "Uttarakhand"),
    BmsCity("goa", "GOA", "Goa", "Goa"),
)

_BY_SLUG = {c.slug: c for c in BMS_CITIES}


def get_city(slug: str) -> BmsCity | None:
    return _BY_SLUG.get((slug or "").strip().lower())


def search_cities(query: str = "") -> list[dict[str, str]]:
    q = (query or "").strip().lower()
    if not q:
        return [c.to_dict() for c in BMS_CITIES]
    return [
        c.to_dict()
        for c in BMS_CITIES
        if q in c.name.lower() or q in c.slug.lower() or q in c.code.lower() or q in c.state.lower()
    ]
