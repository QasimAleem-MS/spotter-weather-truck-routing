"""Open-Meteo hourly forecast client.

* Queried in Open-Meteo's metric defaults (wind km/h, rain and showers mm,
  snowfall cm) and converted in :mod:`routing.domain.units`, so units are
  never implicit.
* Coordinates are rounded to 0.1 degree (about 11 km, close to the model grid
  spacing) before requesting. That makes the cache key exact and lets nearby
  checkpoints share one forecast.
* Many coordinates go in one request (comma-separated lists); batches run in
  parallel and every point's series is cached on its own.
* Times are requested in GMT, so hour indexing is pure UTC arithmetic.

Reading a series at an ETA
--------------------------
Open-Meteo precipitation and snowfall values are *sums over the preceding
hour* (the value stamped 14:00 covers 13:00-14:00). For an ETA of 13:20 the
truck is inside the 13:00-14:00 hour, so rain and snow use the value stamped
at the *next* full hour (ceil). Wind is an instantaneous value, so it uses
the *nearest* hour.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from django.conf import settings
from django.core.cache import cache

from ..domain.geo import LatLon
from ..domain.units import c_to_f, cm_to_in, kmh_to_mph, mm_to_in
from .http import UpstreamError, get_json

log = logging.getLogger(__name__)

HOURLY_VARS = "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall,temperature_2m,weather_code"
BATCH_SIZE = 60


def round_point(p: LatLon) -> LatLon:
    return (round(p[0], 1), round(p[1], 1))


@dataclass
class Reading:
    wind_mph: float | None
    gust_mph: float | None
    rain_in: float | None
    snow_in: float | None
    temp_f: float | None
    weather_code: int | None
    wind_time: datetime
    precip_time: datetime


@dataclass
class HourlySeries:
    start_epoch: int  # epoch seconds of the first hourly value (UTC, on the hour)
    wind_mph: list[float | None]
    gust_mph: list[float | None]
    rain_in: list[float | None]
    snow_in: list[float | None]
    temp_f: list[float | None]
    weather_code: list[int | None]

    def _get(self, arr: list, idx: int):
        if 0 <= idx < len(arr):
            return arr[idx]
        return None

    def index_nearest(self, when: datetime) -> int:
        return round((when.timestamp() - self.start_epoch) / 3600)

    def index_hour_ending(self, when: datetime) -> int:
        return math.ceil((when.timestamp() - self.start_epoch) / 3600 - 1e-9)

    def at(self, when: datetime) -> Reading:
        wi = self.index_nearest(when)
        pi = self.index_hour_ending(when)
        return Reading(
            wind_mph=self._get(self.wind_mph, wi),
            gust_mph=self._get(self.gust_mph, wi),
            rain_in=self._get(self.rain_in, pi),
            snow_in=self._get(self.snow_in, pi),
            temp_f=self._get(self.temp_f, wi),
            weather_code=self._get(self.weather_code, wi),
            wind_time=datetime.fromtimestamp(self.start_epoch + wi * 3600, UTC),
            precip_time=datetime.fromtimestamp(self.start_epoch + pi * 3600, UTC),
        )


def forecast_window(departure_utc: datetime) -> tuple[date, date]:
    """Day range requested for a trip: departure day through +3 days covers the
    longest US truck trip plus the 48-hour heatmap horizon."""
    start = departure_utc.astimezone(UTC).date()
    return start, start + timedelta(days=3)


def _key(p: LatLon, start: date, end: date) -> str:
    return f"om:{p[0]:.1f}:{p[1]:.1f}:{start.isoformat()}:{end.isoformat()}"


def _sum(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    return (a or 0.0) + (b or 0.0)


def _parse_series(block: dict) -> HourlySeries:
    h = block["hourly"]
    times = h["time"]
    start = int(datetime.fromisoformat(times[0]).replace(tzinfo=UTC).timestamp())
    n = len(times)

    def col(name: str) -> list:
        return (h.get(name) or [None] * n)[:n]

    rain_mm = [_sum(r, s) for r, s in zip(col("rain"), col("showers"), strict=True)]
    return HourlySeries(
        start_epoch=start,
        wind_mph=[kmh_to_mph(v) for v in col("wind_speed_10m")],
        gust_mph=[kmh_to_mph(v) for v in col("wind_gusts_10m")],
        rain_in=[mm_to_in(v) for v in rain_mm],
        snow_in=[cm_to_in(v) for v in col("snowfall")],
        temp_f=[c_to_f(v) for v in col("temperature_2m")],
        weather_code=col("weather_code"),
    )


def _fetch_batch(points: Sequence[LatLon], start: date, end: date) -> dict[LatLon, HourlySeries]:
    params = {
        "latitude": ",".join(f"{p[0]:.1f}" for p in points),
        "longitude": ",".join(f"{p[1]:.1f}" for p in points),
        "hourly": HOURLY_VARS,
        "timezone": "GMT",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY
    data = get_json("Open-Meteo", f"{settings.OPEN_METEO_URL}/v1/forecast", params, timeout=30)
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(points):
        raise UpstreamError("Open-Meteo", f"expected {len(points)} locations, got {len(blocks)}")
    out: dict[LatLon, HourlySeries] = {}
    for p, block in zip(points, blocks, strict=True):
        if "hourly" not in block:
            continue
        series = _parse_series(block)
        out[p] = series
        cache.set(_key(p, start, end), series, settings.WEATHER_CACHE_SECONDS)
    return out


def get_series(points: Iterable[LatLon], start: date, end: date) -> dict[LatLon, HourlySeries]:
    """Hourly series for every (rounded) point, from cache where possible."""
    wanted = sorted({round_point(p) for p in points})
    result: dict[LatLon, HourlySeries] = {}
    missing: list[LatLon] = []
    if wanted:
        cached = cache.get_many([_key(p, start, end) for p in wanted])
        for p in wanted:
            s = cached.get(_key(p, start, end))
            if s is not None:
                result[p] = s
            else:
                missing.append(p)
    if missing:
        batches = [missing[i : i + BATCH_SIZE] for i in range(0, len(missing), BATCH_SIZE)]
        with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
            for part in pool.map(lambda b: _fetch_batch(b, start, end), batches):
                result.update(part)
    log.info("weather: %s points, %s from cache, %s fetched", len(wanted), len(wanted) - len(missing), len(missing))
    return result


def resolve_timezone(lat: float, lon: float) -> str:
    """IANA timezone of a coordinate, via Open-Meteo's ``timezone=auto``."""
    p = round_point((lat, lon))
    key = f"tz:{p[0]:.1f}:{p[1]:.1f}"
    hit = cache.get(key)
    if hit:
        return hit
    try:
        data = get_json(
            "Open-Meteo",
            f"{settings.OPEN_METEO_URL}/v1/forecast",
            {"latitude": p[0], "longitude": p[1], "timezone": "auto", "current": "temperature_2m"},
            timeout=8,
            retries=1,
        )
        tz = data.get("timezone") or "UTC"
    except UpstreamError:
        return "UTC"
    cache.set(key, tz, 30 * 24 * 3600)
    return tz
