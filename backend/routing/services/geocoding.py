"""Place search for the origin/destination autocomplete.

Provider chain (both free, no key):
1. Photon (photon.komoot.io), OSM-based, handles addresses and partial input.
2. Open-Meteo Geocoding, used when Photon is slow or unreachable. It matches
   place names (cities, towns), so "Dallas, TX" is split into the name and a
   region hint that ranks matching states first.

A failing provider is skipped for a few minutes (a tiny circuit breaker) so
one slow upstream never makes every keystroke wait for a timeout.
Typing "lat, lon" returns that coordinate directly.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time

from django.conf import settings
from django.core.cache import cache

from .http import UpstreamError, get_json

log = logging.getLogger(__name__)

US_STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
    "DC": "District of Columbia",
}
_STATE_ABBR = {v: k for k, v in US_STATES.items()}

_COORD_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")
_down_until: dict[str, float] = {}
BREAKER_SECONDS = 300


def _place(name: str, region: str, country: str, lat: float, lon: float, kind: str = "place") -> dict:
    parts = [p for p in (name, region, country) if p]
    return {
        "label": ", ".join(dict.fromkeys(parts)),
        "name": name,
        "region": region,
        "country": country,
        "lat": round(lat, 6),
        "lon": round(lon, 6),
        "kind": kind,
    }


def _region_short(state: str, country_code: str) -> str:
    if country_code.upper() == "US":
        return _STATE_ABBR.get(state, state)
    return state


def _photon(q: str, limit: int) -> list[dict]:
    data = get_json(
        "Photon",
        f"{settings.PHOTON_URL}/api/",
        {"q": q, "limit": limit, "lang": "en", "layer": ["city", "district", "locality", "house", "street"]},
        timeout=3.5,
        retries=0,
    )
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        lon, lat = f["geometry"]["coordinates"]
        name = p.get("name") or p.get("street") or ""
        if p.get("housenumber") and p.get("street"):
            name = f"{p['housenumber']} {p['street']}"
        cc = p.get("countrycode", "")
        region = _region_short(p.get("state", ""), cc)
        city = p.get("city", "")
        if city and city != name:
            region = f"{city}, {region}" if region else city
        out.append(_place(name, region, cc.upper() if cc else p.get("country", ""), lat, lon, p.get("type", "place")))
    return out


def _open_meteo(q: str, limit: int) -> list[dict]:
    name, _, hint = q.partition(",")
    hint = hint.strip().lower()
    data = get_json(
        "Open-Meteo Geocoding",
        f"{settings.OPEN_METEO_GEOCODING_URL}/v1/search",
        {"name": name.strip(), "count": 20 if hint else limit, "language": "en", "format": "json"},
        timeout=6,
        retries=1,
    )
    results = data.get("results") or []

    def matches(r: dict) -> bool:
        if not hint:
            return True
        admin = (r.get("admin1") or "").lower()
        abbr = _STATE_ABBR.get(r.get("admin1") or "", "").lower()
        return hint in (admin, abbr, (r.get("country_code") or "").lower(), (r.get("country") or "").lower()) or (
            len(hint) > 2 and admin.startswith(hint)
        )

    ranked = sorted(results, key=lambda r: (not matches(r), -(r.get("population") or 0)))
    out = []
    for r in ranked[:limit]:
        cc = r.get("country_code", "")
        out.append(
            _place(r.get("name", ""), _region_short(r.get("admin1", ""), cc), cc, r["latitude"], r["longitude"], "city")
        )
    return out


PROVIDERS = (("photon", _photon), ("open-meteo", _open_meteo))


def search(q: str, limit: int = 6) -> list[dict]:
    q = q.strip()
    m = _COORD_RE.match(q)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [_place(f"{lat:.4f}, {lon:.4f}", "Coordinates", "", lat, lon, "coordinate")]
    key = "geo:" + hashlib.sha1(f"{q.lower()}|{limit}".encode()).hexdigest()
    hit = cache.get(key)
    if hit is not None:
        return hit
    now = time.time()
    live = [(n, fn) for n, fn in PROVIDERS if _down_until.get(n, 0) <= now] or list(PROVIDERS[-1:])
    last_error: UpstreamError | None = None
    for name, fn in live:
        try:
            results = fn(q, limit)
        except UpstreamError as exc:
            log.warning("geocoder %s failed: %s", name, exc)
            _down_until[name] = time.time() + BREAKER_SECONDS
            last_error = exc
            continue
        if results:
            cache.set(key, results, 24 * 3600)
            return results
        last_error = None
    if last_error:
        raise last_error
    return []
