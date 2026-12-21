"""Matching road-feed locations (PMD fog sectors, NHMP advisories) to a route.
Pure functions only: no I/O, no Django imports.

``RouteIndex`` answers "how far is this point from the route, and at which
route mile is the nearest spot?" in constant time per query using a coarse
grid of route segments, so a 1,500 km route can be tested against dozens of
sectors and advisories in a few milliseconds.

A fog sector counts as *travelled* only when most of it lies on the route
(``SECTOR_MIN_COVERAGE`` of its length within ``SECTOR_BUFFER_KM``). That is
what separates the M-2 from the parallel N-5 (GT Road) even though both start
in Lahore and end near Islamabad: sharing a city exit is not travelling the
corridor.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

from .geo import LatLon

KM_PER_DEG_LAT = 110.57
KM_PER_MI = 1.609344
CELL_DEG = 0.05

SECTOR_BUFFER_KM = 2.0  # a sector sample this close to the route is "on" it
SECTOR_MIN_COVERAGE = 0.6  # share of a sector that must be on the route
SECTOR_SAMPLE_KM = 1.0
ADVISORY_BUFFER_KM = 1.0  # NHMP start/end points this close to the route match


def _kx(lat: float) -> float:
    return 111.32 * math.cos(math.radians(lat))


class RouteIndex:
    def __init__(self, coords: Sequence[LatLon], cum_mi: Sequence[float]):
        if len(coords) != len(cum_mi):
            raise ValueError("coords and cum_mi must have the same length")
        self.coords = list(coords)
        self.cum_mi = list(cum_mi)
        self.grid: dict[tuple[int, int], list[int]] = {}
        for i in range(len(self.coords) - 1):
            (a_lat, a_lon), (b_lat, b_lon) = self.coords[i], self.coords[i + 1]
            for cx in range(self._c(min(a_lon, b_lon)), self._c(max(a_lon, b_lon)) + 1):
                for cy in range(self._c(min(a_lat, b_lat)), self._c(max(a_lat, b_lat)) + 1):
                    self.grid.setdefault((cx, cy), []).append(i)
        if len(self.coords) == 1:
            self.grid.setdefault((self._c(coords[0][1]), self._c(coords[0][0])), []).append(-1)

    @staticmethod
    def _c(v: float) -> int:
        return math.floor(v / CELL_DEG)

    def nearest(self, p: LatLon, radius_km: float) -> tuple[float, float] | None:
        """(distance_km, route_mile) of the closest route point within
        ``radius_km`` of ``p``, else ``None``."""
        lat, lon = p
        kx = _kx(lat)
        rx = math.ceil(radius_km / max(kx * CELL_DEG, 1e-6))
        ry = math.ceil(radius_km / (KM_PER_DEG_LAT * CELL_DEG))
        cx0, cy0 = self._c(lon), self._c(lat)
        seen: set[int] = set()
        best: tuple[float, float] | None = None
        for cx in range(cx0 - rx, cx0 + rx + 1):
            for cy in range(cy0 - ry, cy0 + ry + 1):
                for i in self.grid.get((cx, cy), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    d, mile = self._seg_distance(i, lat, lon, kx)
                    if d <= radius_km and (best is None or d < best[0]):
                        best = (d, mile)
        return best

    def _seg_distance(self, i: int, lat: float, lon: float, kx: float) -> tuple[float, float]:
        if i < 0:
            a = self.coords[0]
            return math.hypot((a[1] - lon) * kx, (a[0] - lat) * KM_PER_DEG_LAT), self.cum_mi[0]
        (a_lat, a_lon), (b_lat, b_lon) = self.coords[i], self.coords[i + 1]
        ax, ay = (a_lon - lon) * kx, (a_lat - lat) * KM_PER_DEG_LAT
        bx, by = (b_lon - lon) * kx, (b_lat - lat) * KM_PER_DEG_LAT
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
        px, py = ax + t * dx, ay + t * dy
        mile = self.cum_mi[i] + t * (self.cum_mi[i + 1] - self.cum_mi[i])
        return math.hypot(px, py), mile


def _len_km(a: LatLon, b: LatLon) -> float:
    lat = (a[0] + b[0]) / 2
    return math.hypot((b[1] - a[1]) * _kx(lat), (b[0] - a[0]) * KM_PER_DEG_LAT)


def sample_line(points: Sequence[LatLon], step_km: float = SECTOR_SAMPLE_KM) -> list[LatLon]:
    out: list[LatLon] = []
    for a, b in itertools.pairwise(points):
        n = max(1, math.ceil(_len_km(a, b) / step_km))
        for k in range(n):
            t = k / n
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    if points:
        out.append(tuple(points[-1]))
    return out


@dataclass(frozen=True)
class SectorMatch:
    coverage: float
    start_mi: float
    end_mi: float


def match_sector(index: RouteIndex, lines: Sequence[Sequence[LatLon]]) -> SectorMatch | None:
    """Where the route travels a sector, as a mile range, or ``None`` when the
    route does not travel it (too little of the sector lies on the route)."""
    samples = [p for line in lines for p in sample_line(line)]
    if not samples:
        return None
    miles = []
    for p in samples:
        hit = index.nearest(p, SECTOR_BUFFER_KM)
        if hit is not None:
            miles.append(hit[1])
    coverage = len(miles) / len(samples)
    if coverage < SECTOR_MIN_COVERAGE or not miles:
        return None
    return SectorMatch(coverage, min(miles), max(miles))


def match_span(
    index: RouteIndex, start: LatLon, end: LatLon | None, buffer_km: float = ADVISORY_BUFFER_KM
) -> tuple[float, float] | None:
    """Mile range of an advisory whose start (and end, when it has one) lie
    on the route; ``None`` otherwise."""
    a = index.nearest(start, buffer_km)
    if a is None:
        return None
    if end is None or _len_km(start, end) < 0.2:
        return (a[1], a[1])
    b = index.nearest(end, buffer_km)
    if b is None:
        return None
    return (min(a[1], b[1]), max(a[1], b[1]))


def segment_bounds(checkpoint_miles: Sequence[float], total_mi: float) -> list[tuple[float, float]]:
    """The stretch each checkpoint represents (same rule as mileage attribution:
    halfway to its neighbours, first from 0, last to the destination)."""
    n = len(checkpoint_miles)
    out = []
    for i in range(n):
        start = 0.0 if i == 0 else (checkpoint_miles[i - 1] + checkpoint_miles[i]) / 2
        end = total_mi if i == n - 1 else (checkpoint_miles[i] + checkpoint_miles[i + 1]) / 2
        out.append((start, end))
    return out


def checkpoints_for_range(bounds: Sequence[tuple[float, float]], lo: float, hi: float) -> list[int]:
    """Checkpoints whose stretch a mile range ``[lo, hi]`` touches enough to
    count. A point (lo == hi) belongs to the stretch that contains it; a range
    belongs to every stretch it covers by at least half of the shorter of the
    two (so a short closure still lands on one checkpoint, and a long fog
    sector on every checkpoint along it)."""
    if hi < lo:
        lo, hi = hi, lo
    if hi - lo < 1e-6:
        for i, (s, e) in enumerate(bounds):
            if s <= lo < e or (i == len(bounds) - 1 and lo >= s):
                return [i]
        return []
    out = []
    for i, (s, e) in enumerate(bounds):
        overlap = min(e, hi) - max(s, lo)
        if overlap <= 0:
            continue
        if overlap >= 0.5 * min(e - s, hi - lo) - 1e-9:
            out.append(i)
    return out


PAKISTAN = [
    # Coarse outline of Pakistan (lon, lat), generous by a few km. Used only to
    # decide whether a route needs the Pakistan road feeds at all.
    (61.55, 24.95), (61.65, 26.25), (62.45, 26.6), (63.2, 26.65), (63.35, 27.25), (62.8, 27.35),
    (62.8, 28.3), (61.9, 28.6), (60.85, 29.85), (62.5, 29.4), (64.1, 29.55), (66.25, 29.9),
    (66.4, 30.95), (66.9, 31.3), (67.75, 31.5), (68.8, 31.6), (69.3, 31.95), (69.5, 33.05),
    (70.0, 33.3), (69.9, 33.95), (71.05, 34.05), (71.1, 34.5), (71.6, 35.1), (71.5, 35.65),
    (71.2, 36.05), (72.5, 36.85), (74.5, 37.05), (75.8, 36.8), (77.85, 35.55), (76.9, 34.9),
    (75.5, 34.65), (74.15, 34.05), (73.95, 33.25), (74.65, 32.85), (74.75, 32.45), (74.6, 31.9),
    (74.62, 31.1), (74.05, 30.45), (73.4, 29.95), (72.95, 29.0), (71.95, 27.85), (70.65, 27.75),
    (69.55, 27.15), (70.15, 26.5), (70.6, 25.7), (71.15, 24.45), (69.55, 24.25), (68.75, 23.65),
    (67.3, 23.85), (66.6, 25.35), (64.5, 25.1), (61.9, 24.9),
]  # fmt: skip


def in_polygon(p: LatLon, poly: Sequence[tuple[float, float]] = PAKISTAN) -> bool:
    lat, lon = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            x = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x:
                inside = not inside
    return inside


def touches_pakistan(points: Sequence[LatLon], max_checks: int = 400) -> bool:
    if not points:
        return False
    step = max(1, len(points) // max_checks)
    return any(in_polygon(p) for p in [*list(points)[::step], points[-1]])
