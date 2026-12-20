"""Corridor weather heatmap: 49 hourly frames (T+0 ... T+48h from departure)
on a grid that is regular in Web Mercator, so the frontend can paint each
frame as a tiny image and let the GPU stretch it over the map with bilinear
smoothing. Only cells within the buffer of at least one route are fetched.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from django.conf import settings

from .domain.geo import LatLon, densify, from_mercator, haversine_mi, min_distance_mi, to_mercator
from .domain.risk import assess
from .services import weather

HOURS = 48
MAX_DIM = 40  # cells along the longer side
MIN_CELL_M = 14_000  # finer than ~14 km adds no information over the model grid
# Heatmap cells sample the forecast on a global 0.25 degree lattice. Nearby
# trips (and repeat runs) then share cached forecasts, which matters because
# Open-Meteo's free tier counts every location against a per-minute quota.
LATTICE_DEG = 0.25


def snap(p: LatLon) -> LatLon:
    return (round(p[0] / LATTICE_DEG) * LATTICE_DEG, round(p[1] / LATTICE_DEG) * LATTICE_DEG)


def _buffer_mi(routes: Sequence[Sequence[LatLon]]) -> float:
    longest = max(sum(haversine_mi(a, b) for a, b in itertools.pairwise(r)) for r in routes)
    return max(40.0, min(110.0, longest * 0.1))


def _thin(points: Sequence[LatLon], min_gap_mi: float) -> list[LatLon]:
    out: list[LatLon] = []
    for p in points:
        if not out or haversine_mi(out[-1], p) >= min_gap_mi:
            out.append(p)
    return out


def build_grid(routes: Sequence[Sequence[LatLon]], max_points: int) -> dict:
    buf = _buffer_mi(routes)
    lats = [p[0] for r in routes for p in r]
    lons = [p[1] for r in routes for p in r]
    pad_lat = buf / 69.0
    pad_lon = buf / (69.172 * math.cos(math.radians(sum(lats) / len(lats))))
    x0, y0 = to_mercator(min(lats) - pad_lat, min(lons) - pad_lon)
    x1, y1 = to_mercator(max(lats) + pad_lat, max(lons) + pad_lon)
    line = _thin([p for r in routes for p in densify(r, 8.0)], 6.0)

    step = max(MIN_CELL_M, max(x1 - x0, y1 - y0) / MAX_DIM)
    while True:
        nx = max(2, math.ceil((x1 - x0) / step))
        ny = max(2, math.ceil((y1 - y0) / step))
        cells: list[int] = []
        points: list[LatLon] = []
        for j in range(ny):  # row 0 is the northern edge
            y = y1 - (j + 0.5) * step
            for i in range(nx):
                x = x0 + (i + 0.5) * step
                p = from_mercator(x, y)
                if min_distance_mi(p, line) <= buf:
                    cells.append(j * nx + i)
                    points.append(p)
        if len(points) <= max_points:
            break
        step *= math.sqrt(len(points) / max_points) * 1.02

    north, west = from_mercator(x0, y1)
    south, east = from_mercator(x0 + nx * step, y1 - ny * step)
    return {
        "nx": nx,
        "ny": ny,
        "bounds": {"north": north, "south": south, "west": west, "east": east},
        "cell_km": round(step / 1000, 1),
        "buffer_mi": round(buf),
        "cells": cells,
        "points": points,
    }


def _grid_and_series(routes: Sequence[Sequence[LatLon]], start, end) -> tuple[dict, list[LatLon], dict, bool]:
    """Full-size grid from Open-Meteo when it answers. When it is rate limited
    the grid is rebuilt with fewer, larger cells so the MET Norway fallback
    (one request per cell) stays within a polite request budget."""
    cap = settings.HEATMAP_FALLBACK_MAX_POINTS
    if not weather.primary_blocked():
        grid = build_grid(routes, settings.HEATMAP_MAX_POINTS)
        points = [snap(p) for p in grid.pop("points")]
        try:
            return grid, points, weather.get_series(points, start, end, fallback_limit=cap), False
        except weather.FallbackTooLarge:
            pass
    grid = build_grid(routes, cap)
    points = [snap(p) for p in grid.pop("points")]
    return grid, points, weather.get_series(points, start, end, fallback_limit=cap), True


def build_heatmap(routes: Sequence[Sequence[LatLon]], departure_utc: datetime, load_lb: float) -> dict:
    start, end = weather.forecast_window(departure_utc)
    grid, points, series, reduced = _grid_and_series(routes, start, end)
    sources = sorted({s.source for s in series.values()})

    frames_time = [departure_utc + timedelta(hours=h) for h in range(HOURS + 1)]
    wind: list[list[float | None]] = []
    precip: list[list[float | None]] = []
    snow: list[list[float | None]] = []
    risk: list[list[int]] = []
    for t in frames_time:
        w_row, p_row, s_row, r_row = [], [], [], []
        for p in points:
            ser = series.get(weather.round_point(p))
            rd = ser.at(t) if ser else None
            w = rd.wind_mph if rd else None
            r = rd.rain_in if rd else None
            s = rd.snow_in if rd else None
            w_row.append(None if w is None else round(w, 1))
            p_row.append(None if r is None else round(r, 3))
            s_row.append(None if s is None else round(s, 3))
            r_row.append(int(assess(w, r, s, load_lb).level))
        wind.append(w_row)
        precip.append(p_row)
        snow.append(s_row)
        risk.append(r_row)

    return {
        **grid,
        "start": departure_utc.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "hours": HOURS,
        "times": [t.astimezone(UTC).isoformat().replace("+00:00", "Z") for t in frames_time],
        "metrics": {"risk": risk, "wind": wind, "precip": precip, "snow": snow},
        "units": {"risk": "level 0-4", "wind": "mph", "precip": "in/hr", "snow": "in/hr"},
        "weather_sources": sources,
        "reduced": reduced,
    }
