"""OSRM client and the 3-alternative strategy.

The public demo server (router.project-osrm.org) needs no key. It returns at
most 2-3 native alternatives and none at all when a via waypoint is used, so
when it gives fewer than three distinct routes we generate more by routing
through a waypoint pushed sideways off the straight origin-destination line,
then drop candidates that mostly overlap a route we already have.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache

from ..domain.geo import LatLon, haversine_mi, offset_waypoint, overlap_ratio
from ..domain.units import m_to_mi
from .http import UpstreamError, get_json

# Offsets tried in order, as a fraction of the straight-line trip length.
VIA_OFFSETS = (0.18, -0.18, 0.32, -0.32, 0.10, -0.10)
MAX_DETOUR_RATIO = 1.45  # discard alternatives over 45% longer than the fastest
DUPLICATE_OVERLAP = 0.85  # >=85% shared road counts as the same route


@dataclass
class RawRoute:
    coords: list[LatLon]
    seg_m: list[float]  # per-segment distance (len = len(coords) - 1)
    seg_s: list[float]  # per-segment car duration
    distance_m: float
    duration_s: float
    via_roads: list[str]
    source: str  # "osrm" | "osrm-via"

    @property
    def distance_mi(self) -> float:
        return m_to_mi(self.distance_m)


def _cache_key(coords: Sequence[LatLon], alternatives: bool) -> str:
    raw = json.dumps([[round(a, 4), round(b, 4)] for a, b in coords]) + str(alternatives)
    return "osrm:" + hashlib.sha1(raw.encode()).hexdigest()


def _via_roads(route: dict) -> list[str]:
    tally: Counter[str] = Counter()
    for leg in route.get("legs", []):
        for step in leg.get("steps", []) or []:
            name = (step.get("ref") or step.get("name") or "").split(";")[0].strip()
            if name:
                tally[name] += step.get("distance", 0)
    return [name for name, _ in tally.most_common(5)]


def _parse(route: dict, source: str) -> RawRoute:
    coords = [(c[1], c[0]) for c in route["geometry"]["coordinates"]]
    seg_m: list[float] = []
    seg_s: list[float] = []
    for leg in route.get("legs", []):
        ann = leg.get("annotation") or {}
        seg_m.extend(ann.get("distance", []))
        seg_s.extend(ann.get("duration", []))
    if len(seg_m) != len(coords) - 1 or len(seg_s) != len(coords) - 1:
        # Fallback: distribute the route totals over haversine segment lengths.
        lens = [haversine_mi(a, b) for a, b in itertools.pairwise(coords)]
        tot = sum(lens) or 1.0
        seg_m = [route["distance"] * x / tot for x in lens]
        seg_s = [route["duration"] * x / tot for x in lens]
    return RawRoute(
        coords=coords,
        seg_m=seg_m,
        seg_s=seg_s,
        distance_m=float(route["distance"]),
        duration_s=float(route["duration"]),
        via_roads=route.get("via_roads") or _via_roads(route),
        source=source,
    )


def fetch_routes(points: Sequence[LatLon], alternatives: bool) -> list[dict]:
    key = _cache_key(points, alternatives)
    hit = cache.get(key)
    if hit is not None:
        return hit
    path = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in points)
    params = {
        "overview": "full",
        "geometries": "geojson",
        "annotations": "distance,duration",
        "steps": "true",
        "alternatives": "3" if alternatives else "false",
    }
    data = get_json("OSRM", f"{settings.OSRM_URL}/route/v1/driving/{path}", params, timeout=25)
    if data.get("code") != "Ok":
        if data.get("code") in ("NoRoute", "NoSegment"):
            return []
        raise UpstreamError("OSRM", data.get("message") or data.get("code", "unknown error"))
    routes = data.get("routes", [])
    for r in routes:  # keep the cache small: summarise road names, drop turn steps
        r["via_roads"] = _via_roads(r)
        for leg in r.get("legs", []):
            leg.pop("steps", None)
    cache.set(key, routes, settings.ROUTE_CACHE_SECONDS)
    return routes


def _is_distinct(candidate: RawRoute, kept: Sequence[RawRoute]) -> bool:
    return all(overlap_ratio(candidate.coords, r.coords) < DUPLICATE_OVERLAP for r in kept)


def get_route_options(origin: LatLon, destination: LatLon, want: int = 3) -> list[RawRoute]:
    """Return up to ``want`` distinct driving routes, fastest native first."""
    native = [_parse(r, "osrm") for r in fetch_routes([origin, destination], alternatives=True)]
    if not native:
        raise UpstreamError("OSRM", "no drivable route between these places")

    fastest = min(r.distance_m for r in native)
    kept: list[RawRoute] = []
    for r in native:
        if r.distance_m <= fastest * MAX_DETOUR_RATIO and _is_distinct(r, kept):
            kept.append(r)
        if len(kept) == want:
            return kept

    # Not enough native alternatives: route through sideways waypoints.
    # Fetch the candidate waypoints in parallel (bounded; the public server
    # asks for light use), then keep them in preference order.
    waypoints = [offset_waypoint(origin, destination, f) for f in VIA_OFFSETS]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda wp: _safe_fetch([origin, wp, destination]), waypoints))
    for routes in results:
        if not routes:
            continue
        cand = _parse(routes[0], "osrm-via")
        if cand.distance_m > fastest * MAX_DETOUR_RATIO:
            continue
        if _is_distinct(cand, kept):
            kept.append(cand)
        if len(kept) == want:
            break
    return kept


def _safe_fetch(points: Sequence[LatLon]) -> list[dict]:
    try:
        return fetch_routes(points, alternatives=False)
    except UpstreamError:
        return []
