"""Geometry helpers on (lat, lon) tuples. Pure functions, no I/O."""

from __future__ import annotations

import bisect
import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass

EARTH_RADIUS_MI = 3958.7613

LatLon = tuple[float, float]


def haversine_mi(a: LatLon, b: LatLon) -> float:
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(min(1.0, math.sqrt(h)))


def cumulative(values: Sequence[float]) -> list[float]:
    out = [0.0]
    for v in values:
        out.append(out[-1] + v)
    return out


@dataclass(frozen=True)
class Sample:
    mile: float
    lat: float
    lon: float
    seconds: float  # elapsed driving time from the origin


def _interp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def point_at(coords: Sequence[LatLon], cum_mi: Sequence[float], cum_s: Sequence[float], mile: float) -> Sample:
    """Interpolate position and elapsed time at ``mile`` along a polyline."""
    if mile <= 0:
        return Sample(0.0, coords[0][0], coords[0][1], 0.0)
    if mile >= cum_mi[-1]:
        return Sample(cum_mi[-1], coords[-1][0], coords[-1][1], cum_s[-1])
    i = bisect.bisect_right(cum_mi, mile) - 1
    seg = cum_mi[i + 1] - cum_mi[i]
    t = 0.0 if seg <= 0 else (mile - cum_mi[i]) / seg
    return Sample(
        mile,
        _interp(coords[i][0], coords[i + 1][0], t),
        _interp(coords[i][1], coords[i + 1][1], t),
        _interp(cum_s[i], cum_s[i + 1], t),
    )


def sample_every(
    coords: Sequence[LatLon],
    cum_mi: Sequence[float],
    cum_s: Sequence[float],
    interval_mi: float,
) -> list[Sample]:
    """Checkpoints at mile 0, interval, 2*interval, ... plus the destination.

    A final stub shorter than 20% of the interval is merged into the
    destination checkpoint so the last two markers never sit on top of
    each other.
    """
    if interval_mi <= 0:
        raise ValueError("interval_mi must be positive")
    total = cum_mi[-1]
    miles = [0.0]
    m = interval_mi
    while m < total - 0.2 * interval_mi:
        miles.append(m)
        m += interval_mi
    miles.append(total)
    return [point_at(coords, cum_mi, cum_s, x) for x in miles]


def simplify(coords: Sequence[LatLon], tolerance_deg: float) -> list[int]:
    """Ramer-Douglas-Peucker. Returns the indices of kept vertices so callers
    can carry parallel arrays (miles, seconds) along with the geometry."""
    n = len(coords)
    if n < 3:
        return list(range(n))
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tolerance_deg * tolerance_deg
    while stack:
        s, e = stack.pop()
        ax, ay = coords[s][1], coords[s][0]
        bx, by = coords[e][1], coords[e][0]
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        best, idx = -1.0, -1
        for i in range(s + 1, e):
            px, py = coords[i][1], coords[i][0]
            if den == 0:
                d2 = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
                d2 = (px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2
            if d2 > best:
                best, idx = d2, i
        if idx != -1 and best > tol2:
            keep[idx] = True
            stack.append((s, idx))
            stack.append((idx, e))
    return [i for i, k in enumerate(keep) if k]


def decimate(coords: Sequence[LatLon], max_points: int) -> list[LatLon]:
    if len(coords) <= max_points:
        return list(coords)
    step = (len(coords) - 1) / (max_points - 1)
    return [coords[round(i * step)] for i in range(max_points)]


def offset_waypoint(origin: LatLon, dest: LatLon, fraction: float) -> LatLon:
    """Point at the midpoint of origin->dest, pushed perpendicular to the
    straight line by ``fraction`` of the straight-line length. Positive values
    push left of the direction of travel, negative push right. Uses a local
    equirectangular projection, accurate enough for a routing hint."""
    lat0 = math.radians((origin[0] + dest[0]) / 2)
    kx = math.cos(lat0)
    ox, oy = origin[1] * kx, origin[0]
    dx, dy = dest[1] * kx, dest[0]
    mx, my = (ox + dx) / 2, (oy + dy) / 2
    vx, vy = dx - ox, dy - oy
    px, py = -vy * fraction, vx * fraction  # rotate +90 degrees
    return (my + py, (mx + px) / kx)


def overlap_ratio(a: Sequence[LatLon], b: Sequence[LatLon], tolerance_mi: float = 3.0) -> float:
    """Share of route ``a`` (sampled) lying within ``tolerance_mi`` of route ``b``."""
    if not a or not b:
        return 0.0
    sa = decimate(a, 160)
    sb = decimate(b, 600)
    lat0 = math.radians(sum(p[0] for p in sa) / len(sa))
    kx = math.cos(lat0) * 69.172
    ky = 69.0
    pts_b = [(p[1] * kx, p[0] * ky) for p in sb]
    tol2 = tolerance_mi * tolerance_mi
    hit = 0
    for p in sa:
        x, y = p[1] * kx, p[0] * ky
        if any((x - bx) ** 2 + (y - by) ** 2 <= tol2 for bx, by in pts_b):
            hit += 1
    return hit / len(sa)


# --- Web Mercator helpers (used by the heatmap grid) -------------------------

_R = 6378137.0


def to_mercator(lat: float, lon: float) -> tuple[float, float]:
    lat = max(min(lat, 85.0), -85.0)
    x = math.radians(lon) * _R
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * _R
    return x, y


def from_mercator(x: float, y: float) -> LatLon:
    lon = math.degrees(x / _R)
    lat = math.degrees(2 * math.atan(math.exp(y / _R)) - math.pi / 2)
    return lat, lon


def min_distance_mi(p: LatLon, line: Sequence[LatLon]) -> float:
    """Approximate distance from ``p`` to the nearest vertex of ``line``
    (callers pass a densified line, so vertex distance is adequate)."""
    kx = math.cos(math.radians(p[0])) * 69.172
    best = float("inf")
    for q in line:
        d = ((p[1] - q[1]) * kx) ** 2 + ((p[0] - q[0]) * 69.0) ** 2
        if d < best:
            best = d
    return math.sqrt(best)


def densify(coords: Sequence[LatLon], step_mi: float) -> list[LatLon]:
    out: list[LatLon] = []
    for a, b in itertools.pairwise(coords):
        d = haversine_mi(a, b)
        n = max(1, int(d // step_mi))
        for k in range(n):
            t = k / n
            out.append((_interp(a[0], b[0], t), _interp(a[1], b[1], t)))
    if coords:
        out.append(coords[-1])
    return out
